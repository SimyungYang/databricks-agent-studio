"""Omnigent pass-through (``omnigent_session`` tool, ``harness.mode = passthrough``) — authoring modes 3.3 안 A.

No model in the loop: the harness hands the question to a managed Omnigent session (remote session API,
Databricks Sandbox host) and returns its answer. Session items become child spans; the turn cost (difference of
``total_cost_usd``) and the Omnigent session id are span attributes, so hub trace · feedback · cost work the same
as for any other agent. Measured overhead vs. direct: +0.2 s.

Bundle = config.yaml (harness) + AGENTS.md (published instructions snapshot) + skills/<leaf>/... (UC Skills files,
read with the runtime SP through the Files API). Skills MCP is not used inside Omnigent — the files are shipped.
"""

from __future__ import annotations

import asyncio
import io
import json
import tarfile
import time
from dataclasses import dataclass, field
from typing import Any

import mlflow
from mlflow.entities import SpanType

API = "/api/2.0/omnigent/v1"


@dataclass
class OmnigentAnswer:
    text: str
    items: list[dict] = field(default_factory=list)
    status: str = "idle"
    cost_usd: float = 0.0
    latency_s: float = 0.0


def answer_of(items: list[dict]) -> str:
    out = []
    for it in items:
        d = it.get("data") or {}
        if it.get("type") == "message" and d.get("role") == "assistant":
            out += [x.get("text", "") for x in d.get("content", []) if x.get("type") in ("output_text", "text")]
    return "\n".join(t for t in out if t)


def config_yaml(name: str, description: str, harness: str) -> str:
    return (f"spec_version: 1\nname: {name}\ndescription: {json.dumps(description, ensure_ascii=False)}\n"
            f"instructions: AGENTS.md\nexecutor:\n  type: omnigent\n  config:\n    harness: {harness}\n")


def agents_md(plan) -> str:
    lines = [plan.prompt.text_snapshot.strip(), ""]
    scope = plan.scope or {}
    if scope.get("allowed") or scope.get("forbidden"):
        lines.append("## 업무 범위")
        lines += [f"- 하는 일: {x}" for x in scope.get("allowed", [])]
        lines += [f"- 하지 않는 일: {x} (요청받으면 정중히 거절)" for x in scope.get("forbidden", [])]
    if plan.skills:
        lines += ["", "## 스킬", "질문에 맞는 스킬이 있으면 skills/ 아래 SKILL.md 를 먼저 읽고 그 절차를 따른다. 파일을 수정하지 않는다."]
        lines += [f"- {s.name}: {s.description}" for s in plan.skills]
    return "\n".join(lines).strip() + "\n"


def pack(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in sorted(files.items()):
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


async def build_bundle(plan, tool: dict, skill_files=None) -> bytes:
    """``skill_files(skill) -> dict[rel_path, bytes]`` (runtime: Files API listing of /Skills/<c>/<s>/<leaf>)."""
    files: dict[str, bytes] = {
        "config.yaml": config_yaml(plan.agent_name, plan.display_name, tool.get("harness", "claude-sdk")).encode(),
        "AGENTS.md": agents_md(plan).encode(),
    }
    for sk in plan.skills:
        got = await asyncio.to_thread(skill_files, sk) if skill_files else {}
        for rel, data in got.items():
            files[f"skills/{sk.name}/{rel}"] = data
    return pack(files)


def list_skill_files(w, catalog: str, schema: str, leaf: str, limit: int = 50,
                     mirror_root: str | None = None) -> dict[str, bytes]:
    """All files of one skill: UC Skills location first, Volume mirror second (same order as ``SkillSource``)."""
    last: Exception | None = None
    for root in [f"/Skills/{catalog}/{schema}/{leaf}"] + ([f"{mirror_root}/{leaf}"] if mirror_root else []):
        try:
            got = _list_tree(w, root, limit)
            if got:
                return got
        except Exception as e:  # noqa: BLE001 — not found / no permission → next location
            last = e
    raise LookupError(f"skill files not found: {leaf} ({type(last).__name__ if last else 'empty'})")


def _list_tree(w, root: str, limit: int) -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    stack = [root]
    while stack and len(out) < limit:
        d = stack.pop()
        for e in w.files.list_directory_contents(d):
            if e.is_directory:
                stack.append(e.path.rstrip("/"))
            else:
                out[e.path[len(root) + 1:]] = w.files.download(e.path).contents.read()
    return out


class OmnigentClient:
    """Remote session API with a WorkspaceClient's auth (user OBO or runtime SP)."""

    def __init__(self, w, http=None, poll_s: float = 2.0) -> None:
        self.w, self.poll_s = w, poll_s
        self._http = http

    def _client(self):
        import httpx

        if self._http is not None:
            return self._http
        headers = self.w.config.authenticate()
        return httpx.Client(base_url=self.w.config.host.rstrip("/"), headers=headers, timeout=120)

    def _close(self, c) -> None:
        if self._http is None:
            c.close()

    def _create(self, bundle: bytes, title: str) -> str:
        c = self._client()
        try:
            return self._create_with(c, bundle, title)
        finally:
            self._close(c)

    def _create_with(self, c, bundle: bytes, title: str) -> str:
        r = c.post(f"{API}/sessions", files={
            "metadata": (None, json.dumps({"title": title, "host_type": "managed"})),
            "bundle": ("bundle.tar.gz", bundle, "application/gzip")})
        if r.status_code >= 400:
            raise RuntimeError(f"Omnigent session create failed: HTTP {r.status_code} {r.text[:300]}")
        d = r.json()
        return str(d.get("session_id") or d.get("id"))

    async def create_session(self, bundle: bytes, *, title: str) -> str:
        with mlflow.start_span(name="omnigent.create_session", span_type=SpanType.TOOL) as sp:
            sid = await asyncio.to_thread(self._create, bundle, title)
            sp.set_attributes({"omnigent.session_id": sid, "omnigent.bundle_bytes": len(bundle)})
            return sid

    def _turn(self, sid: str, question: str, timeout_s: int) -> tuple[OmnigentAnswer, dict]:
        c = self._client()
        try:
            return self._turn_with(c, sid, question, timeout_s)
        finally:
            self._close(c)

    def _turn_with(self, c, sid: str, question: str, timeout_s: int) -> tuple[OmnigentAnswer, dict]:
        before = c.get(f"{API}/sessions/{sid}").json()
        n0, cost0 = len(before.get("items") or []), float(before.get("total_cost_usd") or 0)
        t = time.monotonic()
        r = c.post(f"{API}/sessions/{sid}/events", json={"type": "message", "data": {
            "role": "user", "content": [{"type": "input_text", "text": question}]}})
        if r.status_code >= 400:
            raise RuntimeError(f"Omnigent event failed: HTTP {r.status_code} {r.text[:300]}")
        seen, snap = False, before
        while time.monotonic() - t < timeout_s:
            snap = c.get(f"{API}/sessions/{sid}").json()
            st = snap.get("status")
            seen |= st in ("running", "waiting")
            new = (snap.get("items") or [])[n0:]
            has_answer = any(i.get("type") == "message" and (i.get("data") or {}).get("role") == "assistant" for i in new)
            if st == "failed" or (st == "idle" and has_answer and (seen or len(new) > 1)):
                break
            time.sleep(self.poll_s)
        new = (snap.get("items") or [])[n0:]
        return OmnigentAnswer(text=answer_of(new), items=new, status=snap.get("status") or "unknown",
                              cost_usd=float(snap.get("total_cost_usd") or 0) - cost0,
                              latency_s=round(time.monotonic() - t, 1)), snap

    async def turn(self, sid: str, question: str, *, timeout_s: int = 300) -> OmnigentAnswer:
        with mlflow.start_span(name="omnigent_session", span_type=SpanType.TOOL) as ts:
            ts.set_inputs({"session_id": sid, "question": question})
            ans, snap = await asyncio.to_thread(self._turn, sid, question, timeout_s)
            for it in ans.items:  # session items → child spans (source time kept as an attribute)
                d = it.get("data") or {}
                if it.get("type") == "function_call":
                    with mlflow.start_span(name=f"omni.{d.get('name')}", span_type=SpanType.TOOL) as s:
                        s.set_inputs({"arguments": d.get("arguments")})
                        s.set_attribute("omnigent.created_at", str(it.get("created_at")))
            ts.set_attributes({"omnigent.session_id": sid, "omnigent.harness": str(snap.get("harness") or ""),
                               "omnigent.llm_model": str(snap.get("llm_model") or ""), "omnigent.status": ans.status,
                               "omnigent.turn_cost_usd": round(ans.cost_usd, 6), "omnigent.latency_s": ans.latency_s})
            ts.set_outputs({"answer": ans.text[:2000], "n_items": len(ans.items)})
        if ans.status == "failed":
            raise RuntimeError("Omnigent 세션이 실패했습니다")
        if not ans.text and ans.status != "idle":
            raise TimeoutError(f"Omnigent 세션이 {timeout_s}초 안에 답하지 않았습니다")
        return ans


def skill_files_reader(w, mirror_root: str | None = None) -> Any:
    def read(sk) -> dict[str, bytes]:
        return list_skill_files(w, sk.catalog, sk.schema_, sk.name, mirror_root=mirror_root)

    return read
