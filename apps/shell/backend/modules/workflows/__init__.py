"""/api/workflows — 멀티 에이전트 흐름 (docs/impl-workflows.md).

Source of truth = the agent's Agent Spec ``spec.workflow`` (draft). Nothing about a flow is copied to app tables:
the batch Job is found by name (``as-flow-<project>-<agent>``, test projects ``zz-flow-…``), runs · node states ·
repair come straight from the Jobs API. Interactive preview runs the pure engine with the caller's token:
agent nodes go through the same call path as the hub (runtime / agent app, OBO), Genie through the Conversation API,
UC functions through SQL, model judgements through Unity Gateway.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time as _time
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, ValidationError

from agent_spec.workflow import Node, Workflow, check, errors_of
from backend import repo
from backend.deps import Ctx, ctx
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit

from . import compile_jobs, engine, langgraph_io, members, patterns

log = logging.getLogger("agent_studio.workflows")
router = APIRouter(prefix="/api/workflows", tags=["workflows"])


# ── helpers ─────────────────────────────────────────────────────────────────────────────────────────
async def _builder_agent(conn, x: Ctx, agent_id: str) -> tuple[dict, dict]:
    from backend.modules.builder import _agent_for_builder

    return await _agent_for_builder(conn, x, agent_id)


def _parse(raw: dict | None) -> Workflow:
    try:
        return Workflow.model_validate(raw or {})
    except ValidationError as e:
        errs = [{"loc": ".".join(str(p) for p in er.get("loc", ())), "message": er.get("msg", "")} for er in e.errors()]
        raise Problem(400, "WORKFLOW_INVALID", "흐름 정의가 올바르지 않습니다", errors=errs) from e


def _view(wf: Workflow | None) -> dict:
    if wf is None:
        return {"workflow": None, "issues": [], "ok": True}
    issues = check(wf)
    return {"workflow": wf.dump(), "issues": issues, "ok": not errors_of(issues)}


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _jobs_client():
    """Shell app SP workspace client (owner of flow Jobs). Tests replace this."""
    return get_state().jobs.w


def job_prefix(project_key: str) -> str:
    return "zz-flow" if project_key.startswith("zz-") else "as-flow"


def flow_job_name(project_key: str, agent_name: str) -> str:
    return compile_jobs.job_name(project_key, agent_name, job_prefix(project_key))


_root_cache: dict[str, str] = {}


def bundle_root(w) -> str:
    """Workspace folder that holds the synced ``jobs/`` (same files the platform Jobs run)."""
    env = os.environ.get("AS_BUNDLE_FILES_ROOT")
    if env:
        return env.rstrip("/")
    if "root" in _root_cache:
        return _root_cache["root"]
    jid = os.environ.get("AS_PUBLISH_JOB_ID")
    if not jid:
        raise Problem(409, "BUNDLE_ROOT_UNKNOWN", "배치 작업 파일 위치를 알 수 없습니다", "AS_PUBLISH_JOB_ID 없음")
    j = w.jobs.get(job_id=int(jid))
    f = j.settings.tasks[0].spark_python_task.python_file
    root = f.split("/jobs/")[0]
    _root_cache["root"] = root
    return root


def find_job(w, name: str):
    for j in w.jobs.list(name=name, limit=25):
        if j.settings and j.settings.name == name:
            return j
    return None


TASK_STATE = {"SUCCESS": "succeeded", "FAILED": "failed", "TIMEDOUT": "failed", "CANCELED": "canceled",
              "EXCLUDED": "skipped", "UPSTREAM_FAILED": "skipped", "UPSTREAM_CANCELED": "skipped",
              "SUCCESS_WITH_FAILURES": "succeeded", "MAXIMUM_CONCURRENT_RUNS_REACHED": "failed"}


def task_state(t) -> str:
    st = getattr(t, "state", None)
    res = getattr(getattr(st, "result_state", None), "value", None)
    life = getattr(getattr(st, "life_cycle_state", None), "value", None)
    status = getattr(t, "status", None)
    s_state = getattr(getattr(status, "state", None), "value", None)
    term = getattr(getattr(getattr(status, "termination_details", None), "code", None), "value", None)
    if res:
        return TASK_STATE.get(res, "failed")
    if term == "EXCLUDED" or life == "SKIPPED" or life == "BLOCKED":
        return "skipped" if term in ("EXCLUDED", "UPSTREAM_FAILED", "UPSTREAM_CANCELED") or life == "SKIPPED" else "waiting"
    if life in ("PENDING", "QUEUED", "WAITING_FOR_RETRY") or s_state in ("PENDING", "QUEUED", "BLOCKED"):
        return "waiting"
    if life == "TERMINATED" and term:
        return TASK_STATE.get(term, "failed") if term != "SUCCESS" else "succeeded"
    if life in ("RUNNING", "TERMINATING") or s_state == "RUNNING":
        return "running"
    return "waiting"


def node_of_task(key: str) -> tuple[str, dict]:
    """Task key → (node id, extra) — reverse of compile_jobs naming."""
    m = re.match(r"^(.*?)__r(\d+)$", key)
    if m:
        return m.group(1), {"round": int(m.group(2))}
    for suf, role in (("__approve", "approval"), ("__judge", "judge"), ("__each", "each"), ("__item", "item")):
        if key.endswith(suf):
            return key[: -len(suf)], {"role": role}
    m = re.match(r"^(.*?)__c(\d+)$", key)
    if m:
        return m.group(1), {"role": "check", "round": int(m.group(2))}
    return key, {}


def run_summary(r) -> dict:
    st = getattr(r, "state", None)
    life = getattr(getattr(st, "life_cycle_state", None), "value", None)
    res = getattr(getattr(st, "result_state", None), "value", None)
    state = TASK_STATE.get(res, "failed") if res else ("running" if life in ("RUNNING", "TERMINATING") else
                                                     "waiting" if life in ("PENDING", "QUEUED", "BLOCKED") else
                                                     "failed" if life in ("INTERNAL_ERROR", "SKIPPED") else "running")
    return {"run_id": r.run_id, "state": state, "start_time": r.start_time, "end_time": getattr(r, "end_time", None),
            "duration_ms": getattr(r, "run_duration", None) or getattr(r, "execution_duration", None),
            "trigger": getattr(getattr(r, "trigger", None), "value", None), "url": r.run_page_url,
            "message": getattr(st, "state_message", None) or None}


def run_detail(r, outputs: dict[str, dict] | None = None) -> dict:
    out = run_summary(r)
    nodes: dict[str, dict] = {}
    tasks = []
    for t in r.tasks or []:
        nid, extra = node_of_task(t.task_key)
        s = task_state(t)
        row = {"task_key": t.task_key, "node": nid, "state": s, "start_time": t.start_time, "end_time": t.end_time,
               "duration_ms": getattr(t, "execution_duration", None) or getattr(t, "run_duration", None),
               "attempt": getattr(t, "attempt_number", 0), "run_id": t.run_id, "url": getattr(t, "run_page_url", None),
               **extra, **((outputs or {}).get(t.task_key) or {})}
        tasks.append(row)
        prev = nodes.get(nid)
        rank = {"failed": 5, "running": 4, "waiting": 3, "succeeded": 2, "canceled": 2, "skipped": 1}
        if prev is None or rank.get(s, 0) >= rank.get(prev["state"], 0) and not (s == "skipped" and prev["state"] == "succeeded"):
            nodes[nid] = {"state": s, "task_key": t.task_key, **{k: row[k] for k in ("output", "trace_id", "error") if k in row}}
        if extra.get("round"):
            nodes[nid]["rounds"] = max(nodes[nid].get("rounds", 0), extra["round"])
    out["tasks"] = tasks
    out["nodes"] = nodes
    return out


def parse_task_output(logs: str | None) -> dict:
    from platform_core.jobs import parse_result

    res = parse_result(logs) or {}
    return {k: res[k] for k in ("output", "trace_id", "error") if k in res}


# ── catalog · patterns · candidates ────────────────────────────────────────────────────────────────
@router.get("/catalog", operation_id="workflows_catalog")
async def catalog(x: Ctx = Depends(ctx)):
    return {"node_kinds": patterns.NODE_KINDS, "patterns": patterns.PATTERNS, "call_patterns": members.CALL_PATTERNS}


class PatternIn(BaseModel):
    pattern: str
    targets: list[dict] = []


@router.post("/pattern", operation_id="workflows_pattern")
async def pattern(body: PatternIn, x: Ctx = Depends(ctx)):
    try:
        raw = patterns.build(body.pattern, body.targets)
    except ValueError as e:
        raise Problem(400, "UNKNOWN_PATTERN", "모르는 패턴입니다", str(e)) from e
    return _view(_parse(raw))


def rank(items: list[dict], q: str) -> list[dict]:
    """Lexical score on name + description (word and 2-char Korean pieces) — 찾기 · 추천."""
    q = (q or "").strip().lower()
    if not q:
        return items
    words = set(re.findall(r"[a-z0-9]+|[가-힣]+", q))
    grams = {w[i:i + 2] for w in words if re.match(r"[가-힣]", w) for i in range(max(1, len(w) - 1))}

    def score(it: dict) -> float:
        text = f"{it.get('name', '')} {it.get('description') or ''}".lower()
        s = sum(3 for w in words if w in text) + sum(1 for g in grams if g in text)
        return s + (2 if q in (it.get("name") or "").lower() else 0)

    scored = [(score(it), i, it) for i, it in enumerate(items)]
    return [it | {"score": s} for s, _, it in sorted(scored, key=lambda t: (-t[0], t[1]))]


@router.get("/candidates", operation_id="workflows_candidates")
async def candidates(agent_id: str | None = None, q: str = "", source: str = "", x: Ctx = Depends(ctx)):
    """Agents a node can call: hub agents the caller may use · Genie Agents (caller's token) · external A2A cards."""
    from backend.modules.hub import can_use, is_code_app

    st = get_state()
    out: list[dict] = []
    warnings: list[str] = []
    async with st.engine.connect() as conn:
        pub_all = await repo.published_agents_any(conn)  # every runtime — agent apps included (dedupe: newest)
    seen_ids: set[str] = set()
    pub = []
    for a in pub_all:
        if str(a["id"]) not in seen_ids and not str(a.get("runtime_id") or "").endswith("~preview"):
            seen_ids.add(str(a["id"]))
            pub.append(a)
    for a in pub:
        if str(a["id"]) == str(agent_id) or not can_use(x, a.get("allowed_groups")):
            continue
        src = "code" if is_code_app(a) else "hub"
        out.append({"source": src, "ref": f"hub://{a['id']}", "name": a["display_name"], "project_key": a["project_key"],
                    "description": a.get("description"), "semver": a.get("semver")})
    if agent_id and source in ("", "hub", "draft"):  # 이 과제 초안 — 그 자리에서 만든 서브에이전트 (미리보기 배치로 부름)
        try:
            async with st.engine.connect() as conn:
                me = await repo.get_agent(conn, agent_id)
                p = await repo.get_project(conn, me["project_key"]) if me else None
                drafts = await repo.list_agents(conn, [me["project_id"]]) if me else []
            from backend.deps import project_roles

            if p and project_roles(x, p) & {"owners", "developers", "admin"}:
                pub_ids = {str(a["id"]) for a in pub}
                for d in drafts:
                    if str(d["id"]) in pub_ids or str(d["id"]) == str(agent_id) or d.get("hub_status") == "archived" \
                            or d.get("archived_at"):
                        continue
                    out.append({"source": "hub", "ref": f"hub://{d['id']}", "name": d["display_name"], "draft": True,
                                "project_key": d.get("project_key"), "description": d.get("description")})
        except Exception as e:  # noqa: BLE001 — drafts are a convenience
            warnings.append(f"이 과제 초안을 읽지 못했습니다 ({type(e).__name__})")
    if x.caller.user_token and source in ("", "genie"):
        try:
            from platform_core.identity import user_client_from

            w = user_client_from(x.caller)
            sp = await asyncio.to_thread(lambda: w.genie.list_spaces(page_size=100))
            for s in (getattr(sp, "spaces", None) or [])[:100]:
                out.append({"source": "genie", "ref": f"genie://{s.space_id}", "name": s.title or s.space_id,
                            "description": getattr(s, "description", None)})
        except Exception as e:  # noqa: BLE001 — Genie list is optional
            warnings.append(f"Genie 에이전트 목록을 읽지 못했습니다 ({type(e).__name__})")
    if source in ("", "a2a"):
        try:
            from sqlalchemy import select

            from backend.modules.hub_access import external_agents

            async with st.engine.connect() as conn:
                ext = repo.rows((await conn.execute(select(external_agents).where(external_agents.c.status == "active"))).all())
            for e in ext:
                url = e.get("card_url") or e.get("url") or ""
                out.append({"source": "a2a", "ref": url, "name": e.get("name") or e.get("display_name") or url,
                            "description": e.get("description")})
        except Exception as e:  # noqa: BLE001
            warnings.append(f"외부 에이전트 목록을 읽지 못했습니다 ({type(e).__name__})")
    if source == "draft":
        out = [o for o in out if o.get("draft")]
    elif source:
        out = [o for o in out if o["source"] == source or (source == "hub" and o["source"] == "code")]
    return {"items": rank(out, q)[:100], "warnings": warnings}


# ── read · save ─────────────────────────────────────────────────────────────────────────────────────
@router.get("/agents/{agent_id}", operation_id="workflows_get")
async def get_flow(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    raw = ((a.get("draft_spec") or {}).get("spec") or {}).get("workflow")
    wf = _parse(raw) if raw else None
    return _view(wf) | {"agent": {"id": str(a["id"]), "name": a["name"], "display_name": a["display_name"],
                                  "project_key": p["key"]},
                        "job_name": flow_job_name(p["key"], a["name"])}


class SaveIn(BaseModel):
    workflow: dict | None = None


def fold_supervisor(spec: dict, wf: Workflow | None, previous: dict | None) -> None:
    """Supervisor pattern → Spec ``tools`` (agents as tools — the harness path that exists today).
    Tools folded from the previous flow (same ids as its agent nodes) are replaced; other tools stay."""
    prev_ids = {n.get("id") for n in ((previous or {}).get("nodes") or []) if n.get("kind") == "agent"}
    tools = [t for t in spec.get("tools") or [] if t.get("id") not in prev_ids]
    if wf is not None and wf.pattern == "supervisor":
        have = {t.get("id") for t in tools}
        tools += [t for t in patterns.supervisor_tools(wf.dump()) if t["id"] not in have]
    spec["tools"] = tools


@router.put("/agents/{agent_id}", operation_id="workflows_save")
async def save_flow(agent_id: str, body: SaveIn, x: Ctx = Depends(ctx)):
    from backend.modules.builder import _validated

    wf = _parse(body.workflow) if body.workflow is not None else None
    st = get_state()
    async with st.engine.begin() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
        draft = json.loads(json.dumps(a.get("draft_spec") or {}))
        spec = draft.setdefault("spec", {})
        previous = spec.get("workflow")
        fold_supervisor(spec, wf, previous)
        if wf is None:
            spec.pop("workflow", None)
        else:
            spec["workflow"] = wf.dump()
        await repo.save_draft(conn, agent_id, draft)
        await audit.record(conn, actor=x.email, action="agent.workflow.save", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"pattern": wf.pattern if wf else None,
                                                       "nodes": len(wf.nodes) if wf else 0})
    return _view(wf) | {"validation": _validated(draft)}


# ── interactive preview (engine + caller's identity) ───────────────────────────────────────────────
class PreviewIn(BaseModel):
    input: str = Field(default="", max_length=8000)
    params: dict[str, str] = {}
    workflow: dict | None = None  # unsaved canvas (default: saved draft)
    auto_approve: bool = True


def tool_events(item: dict) -> list[tuple[str, str, str, str]]:
    """Runtime ``message`` item (LangChain message dump) → [(start|done, tool name, call id, text)] — the lead's tool
    calls as they happen (감독형: 구성원 = 대표의 도구, harness names them ``ask_<node id>`` · genie ``<node id>``)."""
    if not isinstance(item, dict):
        return []
    if item.get("type") in ("ai", "AIMessageChunk"):
        return [("start", str(c.get("name") or ""), str(c.get("id") or ""), "") for c in item.get("tool_calls") or []
                if isinstance(c, dict)]
    if item.get("type") == "tool":
        c = item.get("content")
        text = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False, default=str)
        return [("error" if item.get("status") == "error" else "done", str(item.get("name") or ""),
                 str(item.get("tool_call_id") or ""), text[:2000])]
    return []


def member_of_tool(name: str, member_ids: set[str]) -> str | None:
    """Harness tool name → member node id (``ask_<id>`` for hub agents, ``<id>`` for Genie)."""
    nid = name.removeprefix("ask_") if name.startswith("ask_") and name.removeprefix("ask_") in member_ids else name
    return nid if nid in member_ids else None


async def _ask_runtime(agent_ref: str, text: str, token: str, client=None, on_tool=None) -> dict:
    from backend.runtime_client import text_of_delta

    cl = client or get_state().runtime
    answer, trace_id = [], None
    async for ev in cl.stream(agent_ref=agent_ref, message=text, session_id=f"flow-{uuid.uuid4()}", user_token=token,
                              channel="flow"):
        if on_tool is not None and ev.type == "message":
            for te in tool_events(ev.data.get("message") or {}):
                on_tool(*te)
        if ev.type == "error" or ev.data.get("error"):  # same reading as hub chat
            e = ev.data.get("error") or ev.data
            e = e if isinstance(e, dict) else {"message": str(e)}
            raise RuntimeError(f"{e.get('code') or 'RUNTIME_ERROR'}: {str(e.get('message') or '')[:300]}")
        if ev.type == "delta":
            answer.append(text_of_delta(ev.data.get("content")))
        elif ev.type == "interrupt":
            raise RuntimeError("하위 에이전트가 사람 승인을 기다립니다 — 미리보기에서는 승인 도구를 부를 수 없습니다")
        elif ev.type == "trace":
            trace_id = ev.data.get("trace_id") or trace_id
            if ev.data.get("status") == "failed" and not answer:
                raise RuntimeError("하위 에이전트가 답하지 못했습니다")
        elif ev.type == "message" and not answer:
            answer.append(str(ev.data.get("content") or ""))
    return {"answer": "".join(answer), "trace_id": trace_id}


async def placement_any(conn, agent_id: str) -> dict | None:
    """Active placement of a published agent — its own agent app first, then the shared runtime / code app."""
    from sqlalchemy import and_, desc, select

    from platform_core.schema import placements

    rows = repo.rows((await conn.execute(select(placements).where(and_(
        placements.c.agent_id == agent_id, placements.c.active.is_(True))).order_by(desc(placements.c.updated_at)))).all())
    rows = [r for r in rows if not str(r["runtime_id"]).endswith("~preview")]
    if not rows:
        return None
    rt = get_state().settings.runtime_id
    return next((r for r in rows if r["runtime_id"] != rt and not str(r["runtime_id"]).startswith("app:")), None) or rows[0]


async def resolve_hub(x: Ctx, agent_id: str) -> tuple[dict, dict, dict]:
    """Published agent on any runtime — its own agent app (placements/<app>/…), the shared runtime or a code app.
    Same permission rule as the hub (placement allowed groups · 허브 공식)."""
    from backend.modules.hub import can_use

    st = get_state()
    async with st.engine.connect() as conn:
        a = await repo.get_agent(conn, agent_id)
        if a is None:
            raise not_found("에이전트")
        pl = await placement_any(conn, agent_id)
        if pl is None:
            raise Problem(404, "AGENT_NOT_PLACED", "아직 게시되지 않았거나 배치 중입니다")
        if not can_use(x, pl["allowed_groups"]):
            from backend.modules.hub_access import official_map

            if agent_id not in await official_map(conn):
                raise Problem(403, "AGENT_ACCESS_DENIED", "이 에이전트를 쓸 권한이 없습니다")
        v = await repo.get_version(conn, pl["agent_version_id"])
    return a, v, pl


def agent_client(v: dict, pl: dict):
    """Where a hub agent is served (docs/impl-agent-apps.md): its own agent app (same contract as the shared runtime,
    agent_ref required), an imported code app, or the shared runtime (None = default client)."""
    from backend.modules.hub import is_code_app
    from backend.runtime_client import CodeAppClient, RemoteRuntimeClient

    comp = v.get("compiled") or {}
    if comp.get("runtime_kind") == "agent_app" and comp.get("app_url"):
        return RemoteRuntimeClient(comp["app_url"])
    if is_code_app(pl) and comp.get("app_url"):
        return CodeAppClient(comp["app_url"])
    return None


def make_callbacks(x: Ctx, agent: dict, project: dict, model_service: str | None, on_tool=None):
    """Side effects of the engine with the caller's identity (no app SP on any data path).
    ``on_tool(kind, name, call_id, text)`` = the lead's tool calls while it answers (감독형 미리보기 캔버스 표시)."""
    token = x.caller.user_token

    async def call_agent(node: Node, text: str) -> dict:
        t = node.target
        assert t is not None
        if t.source == "genie":
            from platform_core.identity import user_client_from

            w = user_client_from(x.caller)
            space = t.ref.removeprefix("genie://")
            msg = await asyncio.to_thread(w.genie.start_conversation_and_wait, space, text)
            parts = []
            for att in getattr(msg, "attachments", None) or []:
                if getattr(att, "text", None) and att.text.content:
                    parts.append(att.text.content)
                if getattr(att, "query", None):
                    q = att.query
                    parts.append((q.description or "") + (f"\n```sql\n{q.query}\n```" if q.query else ""))
            return {"answer": "\n\n".join(p for p in parts if p) or (getattr(msg, "content", "") or "")}
        if t.source == "a2a":  # 연결 › 외부 에이전트 (A2A 담당의 호출 함수 — 셸 안에서 바로)
            try:
                from backend.modules.a2a import call as a2a_call
            except ImportError as e:
                raise RuntimeError("외부 A2A 에이전트 호출 기능이 아직 배포되지 않았습니다") from e
            r = await a2a_call(x, t.ref, text)
            body = r.get("text") or (json.dumps(r.get("artifacts"), ensure_ascii=False) if r.get("artifacts") else "")
            if str(r.get("state", "")).endswith("INPUT_REQUIRED"):
                raise RuntimeError("외부 에이전트가 추가 입력(사람 승인)을 기다립니다")
            return {"answer": body}
        if t.ref == "self":
            from backend.modules.studio import preview_ref

            return await _ask_runtime(preview_ref(str(agent["id"])), text, token, on_tool=on_tool)
        target = t.ref.removeprefix("hub://")
        try:
            _, v, pl = await resolve_hub(x, target)
        except Problem as e:
            if e.status != 404 or not await _can_build(x, target):
                raise
            from backend.modules.studio import preview_ref  # 이 과제 초안 서브에이전트 — 미리보기 배치로

            return await _ask_runtime(preview_ref(target), text, token)
        return await _ask_runtime(f"{target}@{v['semver']}", text, token, agent_client(v, pl))

    async def call_llm(node: Node, messages: list[dict]) -> str:
        svc = node.model or model_service
        if not svc:
            raise RuntimeError("과제 모델 서비스가 없어 모델을 부를 수 없습니다")
        if node.skills:
            messages = with_skills(messages, await read_skills(x, list(node.skills)))
        return await chat_with_tools(x, svc, messages, list(node.tools), effort=node.effort)

    async def call_sql(node: Node, sql: str, params: dict[str, str] | None = None) -> str:
        return await run_sql(x, sql, params)

    async def call_tool(node: Node, args_text: str) -> str:
        tl = node.tool
        assert tl is not None
        if tl.kind != "uc_function":
            raise RuntimeError("미리보기에서는 UC 함수 도구만 부를 수 있습니다")
        return await run_uc_function(x, tl.ref, args_text)

    async def judge(question: str, text: str) -> bool:
        if not model_service:
            raise RuntimeError("과제 모델 서비스가 없어 판정할 수 없습니다")
        from platform_core.identity import user_client_from

        w = user_client_from(x.caller)
        msgs = [{"role": "system", "content": "질문에 '예' 또는 '아니오' 한 단어로만 답하세요."},
                {"role": "user", "content": f"{question}\n\n---\n{text[:6000]}"}]
        r = await asyncio.to_thread(w.api_client.do, "POST", "/ai-gateway/mlflow/v1/chat/completions",
                                    body={"model": model_service, "messages": msgs, "max_tokens": 16})
        c = ((r.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        if isinstance(c, list):
            c = "".join(p.get("text", "") for p in c if isinstance(p, dict))
        return yes(c)

    return {"call_agent": call_agent, "call_tool": call_tool, "judge": judge, "call_llm": call_llm, "call_sql": call_sql}


def skill_path(ref: str) -> str:
    """UC 스킬 c.s.name → 스킬 묶음 파일 (``/Skills/<c>/<s>/<name>/SKILL.md``, 스킬 화면과 같은 곳)."""
    c, s, name = ref.split(".", 2)
    return f"/Skills/{c}/{s}/{name}/SKILL.md"


def skill_body(text: str) -> str:
    return re.sub(r"\A---\n.*?\n---\n", "", text or "", count=1, flags=re.S).strip()


def with_skills(messages: list[dict], bodies: dict[str, str]) -> list[dict]:
    """스킬 본문을 지침 앞에 — 노드 지침(system)이 있으면 그 앞에 붙이고, 없으면 system 하나를 더함."""
    if not bodies:
        return messages
    head = "\n\n".join(f"따를 스킬 — {ref.split('.')[-1]}\n{b[:6000]}" for ref, b in bodies.items())
    if messages and messages[0].get("role") == "system":
        return [{"role": "system", "content": head + "\n\n---\n" + str(messages[0]["content"])}, *messages[1:]]
    return [{"role": "system", "content": head}, *messages]


async def read_skills(x: Ctx, refs: list[str]) -> dict[str, str]:
    """SKILL.md 를 부를 때마다 읽음 (원본 = UC 스킬, 사본 없음) — 읽을 권한이 없으면 그 스킬은 오류."""
    from backend.modules.skills import DBX

    out = {}
    for ref in refs[:5]:
        try:
            out[ref] = skill_body(await asyncio.to_thread(DBX.read_file, x.caller.user_token, skill_path(ref)))
        except Exception as e:  # noqa: BLE001
            raise RuntimeError(f"스킬 {ref} 를 읽지 못했습니다 ({type(e).__name__}) — 스킬 읽기 권한을 확인하세요") from e
    return out


async def _can_build(x: Ctx, agent_id: str) -> bool:
    from backend.deps import project_roles

    try:
        async with get_state().engine.connect() as conn:
            a = await repo.get_agent(conn, agent_id)
            p = await repo.get_project(conn, a["project_key"]) if a else None
    except Exception:  # noqa: BLE001 — malformed id
        return False
    return bool(p and project_roles(x, p) & {"owners", "developers", "admin"})


async def _gateway_chat(x: Ctx, body: dict) -> dict:
    from platform_core.identity import user_client_from

    w = user_client_from(x.caller)
    return await asyncio.to_thread(w.api_client.do, "POST", "/ai-gateway/mlflow/v1/chat/completions", body=body)


def _content(msg: dict) -> str:
    c = msg.get("content") or ""
    if isinstance(c, list):
        c = "".join(p.get("text", "") for p in c if isinstance(p, dict))
    return str(c)


async def function_tool(x: Ctx, ref: str) -> dict:
    """UC function → chat tool schema (name = c__s__f) from the function's parameters (caller's token)."""
    from platform_core.identity import user_client_from

    w = user_client_from(x.caller)
    f = await asyncio.to_thread(w.functions.get, ref)
    props, req = {}, []
    for p in (getattr(getattr(f, "input_params", None), "parameters", None) or []):
        tn = str(getattr(getattr(p, "type_name", None), "value", "") or "STRING").upper()
        jt = "integer" if tn in ("INT", "LONG", "SHORT", "BYTE") else "number" if tn in ("DOUBLE", "FLOAT", "DECIMAL") else \
            "boolean" if tn == "BOOLEAN" else "string"
        props[p.name] = {"type": jt, "description": getattr(p, "comment", None) or p.name}
        if getattr(p, "parameter_default", None) is None:
            req.append(p.name)
    return {"type": "function", "function": {"name": ref.replace(".", "__")[:64], "description": (f.comment or ref)[:1000],
                                             "parameters": {"type": "object", "properties": props, "required": req}}}


EFFORT_TOKENS = {"low": 2048, "medium": 8192, "high": 16384}


def effort_body(svc: str, effort: str) -> dict:
    """생각 깊이 → Unity AI Gateway chat params (docs: query-reason-models). Claude = adaptive thinking +
    ``output_config.effort``; GPT · Gemini · others = ``reasoning_effort``. ``auto`` = the model's default (nothing)."""
    if not effort or effort == "auto":
        return {}
    if "claude" in (svc or "").lower():
        return {"thinking": {"type": "adaptive"}, "output_config": {"effort": effort},
                "max_tokens": EFFORT_TOKENS[effort] + 4096}
    return {"reasoning_effort": effort}


async def _chat(x: Ctx, body: dict, effort: str = "auto") -> dict:
    """Gateway chat with 생각 깊이; a model that refuses the reasoning params gets the same call without them."""
    extra = effort_body(body.get("model", ""), effort)
    if not extra:
        return await _gateway_chat(x, body)
    try:
        return await _gateway_chat(x, {**body, **extra, "max_tokens": max(body.get("max_tokens", 0), extra.get("max_tokens", 0))})
    except Exception as e:  # noqa: BLE001 — 400 for params the model does not take → its default depth
        if "400" not in str(e) and "INVALID" not in str(e).upper() and "BAD_REQUEST" not in str(e).upper():
            raise
        log.info("model %s refused reasoning params (%s) — default depth", body.get("model"), type(e).__name__)
        return await _gateway_chat(x, body)


async def chat_with_tools(x: Ctx, svc: str, messages: list[dict], tools: list[str], max_rounds: int = 5,
                          effort: str = "auto") -> str:
    """모델 호출 노드 — Unity AI Gateway chat; with tools the model may call UC functions (caller's identity)."""
    if not tools:
        r = await _chat(x, {"model": svc, "messages": messages, "max_tokens": 2048}, effort)
        return _content(((r.get("choices") or [{}])[0].get("message") or {}))
    schemas = [await function_tool(x, t) for t in tools]
    by_name = {s["function"]["name"]: t for s, t in zip(schemas, tools, strict=True)}
    msgs = list(messages)
    for _ in range(max_rounds):
        r = await _chat(x, {"model": svc, "messages": msgs, "tools": schemas, "max_tokens": 2048}, effort)
        m = ((r.get("choices") or [{}])[0].get("message") or {})
        calls = m.get("tool_calls") or []
        if not calls:
            return _content(m)
        msgs.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": calls})
        for c in calls:
            fn = (c.get("function") or {})
            ref = by_name.get(fn.get("name") or "")
            try:
                out = await run_uc_function(x, ref, fn.get("arguments") or "{}") if ref else "모르는 도구"
            except Exception as e:  # noqa: BLE001 — the model sees the error and may answer without it
                out = f"오류: {type(e).__name__}: {str(e)[:200]}"
            msgs.append({"role": "tool", "tool_call_id": c.get("id"), "content": out})
    return "도구를 너무 여러 번 불러 멈췄습니다"


async def run_sql(x: Ctx, sql: str, params: dict[str, str] | None = None) -> str:
    """코드(SQL) 노드 — caller's token on the platform warehouse; rows as JSON (first 200). ``params`` = named
    parameters (``:input``) — values are bound, never put into the SQL text."""
    from databricks.sdk.service.sql import StatementParameterListItem

    from platform_core.identity import user_client_from

    w = user_client_from(x.caller)
    ps = [StatementParameterListItem(name=k, value=str(v)) for k, v in (params or {}).items()] or None
    r = await asyncio.to_thread(w.statement_execution.execute_statement, statement=sql, parameters=ps,
                                warehouse_id=os.environ.get("AS_WAREHOUSE_ID", ""), wait_timeout="30s")
    if r.status and r.status.error:
        raise RuntimeError(r.status.error.message or "SQL 오류")
    cols = [c.name for c in (r.manifest.schema.columns or [])] if r.manifest and r.manifest.schema else []
    rows = ((r.result.data_array if r.result else None) or [])[:200]
    return json.dumps([dict(zip(cols, row, strict=False)) for row in rows], ensure_ascii=False)


def yes(text: str) -> bool:
    t = (text or "").strip().lower()
    return t.startswith(("예", "네", "yes", "true", "y", "맞"))


ARG_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,63}$")


def function_sql(ref: str, args: dict) -> tuple[str, list[dict]]:
    """``SELECT c.s.f(a => :a, …)`` with named parameters (values never interpolated)."""
    if not re.match(r"^[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_]+$", ref):
        raise ValueError("함수 이름이 올바르지 않습니다")
    names = [k for k in args if ARG_NAME.match(k)]
    sql = f"SELECT {ref}(" + ", ".join(f"{k} => :{k}" for k in names) + ") AS result"
    return sql, [{"name": k, "value": args[k] if isinstance(args[k], str) else json.dumps(args[k], ensure_ascii=False)}
                 for k in names]


async def run_uc_function(x: Ctx, ref: str, args_text: str) -> str:
    from platform_core.identity import user_client_from

    try:
        args = json.loads(args_text) if args_text.strip().startswith("{") else {}
    except ValueError:
        args = {}
    sql, params = function_sql(ref, args)
    wh = os.environ.get("AS_WAREHOUSE_ID", "")
    w = user_client_from(x.caller)
    from databricks.sdk.service.sql import StatementParameterListItem

    r = await asyncio.to_thread(w.statement_execution.execute_statement, statement=sql, warehouse_id=wh,
                                parameters=[StatementParameterListItem(name=p["name"], value=p["value"]) for p in params],
                                wait_timeout="30s")
    if r.status and r.status.error:
        raise RuntimeError(r.status.error.message or "SQL 오류")
    rows = (r.result.data_array if r.result else None) or []
    return str(rows[0][0]) if rows and rows[0] else ""


PREVIEW_IGNORES = {"W09"}  # 예약 · 배치 규칙 — 미리보기는 부르는 사람 권한으로 돎


def supervisor_members(wf: Workflow) -> tuple[str | None, set[str]]:
    """감독형 — (대표 노드 id, 구성원 노드 id) : 구성원은 대표의 도구로 접혀 대표 안에서 불림."""
    if wf.pattern != "supervisor":
        return None, set()
    lead = next((n.id for n in wf.nodes if n.kind == "agent" and n.target and n.target.ref == "self" and not n.disabled), None)
    return lead, {n.id for n in wf.nodes if n.kind == "agent" and n.target and n.target.ref not in ("self", "")
                  and not n.disabled}


@router.post("/agents/{agent_id}/preview", operation_id="workflows_preview")
async def preview(agent_id: str, body: PreviewIn, x: Ctx = Depends(ctx)):
    st = get_state()
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행이 꺼져 있어 미리보기를 할 수 없습니다")
    async with st.engine.begin() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
        res = [r for r in await repo.project_resources(conn, p["id"]) if r["kind"] == "model_service"]
        await audit.record(conn, actor=x.email, action="agent.workflow.preview", target_type="agent", target_id=agent_id,
                           project_id=p["id"])
    raw = body.workflow if body.workflow is not None else ((a.get("draft_spec") or {}).get("spec") or {}).get("workflow")
    if not raw:
        raise Problem(409, "NO_WORKFLOW", "아직 흐름이 없습니다")
    wf = _parse(raw)
    errs = [i for i in errors_of(check(wf)) if i["rule"] not in PREVIEW_IGNORES]
    if errs:
        raise Problem(409, "WORKFLOW_HAS_ERRORS", "흐름에 고칠 곳이 있습니다", issues=errs)
    model_service = (res[0]["natural_key"] if res else None) or _model_of(a.get("draft_spec") or {}) or None
    lead, mids = supervisor_members(wf)
    q: asyncio.Queue = asyncio.Queue()
    started: dict[str, float] = {}

    def on_tool(kind: str, name: str, call_id: str, text: str) -> None:
        nid = member_of_tool(name, mids)
        if nid is None:
            return
        if kind == "start":
            started[call_id or nid] = _time.monotonic()
            q.put_nowait({"type": "member_start", "node": nid, "via": lead, "tool": name})
        else:
            t0 = started.pop(call_id or nid, None)
            q.put_nowait({"type": "member_done" if kind == "done" else "member_error", "node": nid, "via": lead,
                          "tool": name, "output": text[:2000], "ms": int((_time.monotonic() - t0) * 1000) if t0 else None,
                          **({"error": text[:300]} if kind == "error" else {})})

    cbs = make_callbacks(x, a, p, model_service, on_tool=on_tool if mids else None)

    async def approve(node: Node, text: str) -> bool:
        return body.auto_approve

    async def pump() -> None:
        try:
            async for ev in engine.run_flow(wf, body.input, approve=approve, params=body.params, **cbs):
                q.put_nowait(ev)
        except Exception as e:  # noqa: BLE001
            q.put_nowait({"type": "done", "ok": False, "error": f"{type(e).__name__}: {str(e)[:300]}"})
        finally:
            q.put_nowait(None)

    async def gen():
        yield _sse("start", {"nodes": [n.id for n in wf.nodes if not n.disabled], "auto_approve": body.auto_approve,
                             "members_via": lead, "members": sorted(mids)})
        task = asyncio.create_task(pump())
        try:
            while (ev := await q.get()) is not None:
                yield _sse(ev["type"], ev)
        finally:
            task.cancel()

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


def member_spans(spans: list[dict], members: dict[str, dict]) -> dict[str, dict]:
    """Trace spans (observe.span_tree) → member node id → {calls, ms, status, errors} — 감독형 미리보기 '부른 구성원'.
    Tool spans are named by the harness tool (``ask_<id>`` · Genie ``<id>``), hub sub-agents also leave
    ``subagent:<agent name>``. ``members`` = node id → {"agent_name"}."""
    ids = set(members)
    by_name = {m.get("agent_name"): nid for nid, m in members.items() if m.get("agent_name")}
    out: dict[str, dict] = {}
    for s in spans:
        nm = str(s.get("name") or "")
        nid = member_of_tool(nm, ids) if s.get("type") in ("TOOL", "", None, "UNKNOWN", "CHAIN") else None
        if nid is None and nm.startswith("subagent:"):
            nid = by_name.get(nm.removeprefix("subagent:"))
            if nid is not None and nid in out and out[nid].get("_tool"):
                continue  # same call already counted from its tool span
        if nid is None:
            continue
        r = out.setdefault(nid, {"calls": 0, "ms": 0, "errors": 0, "_tool": False})
        r["calls"] += 1
        r["ms"] += int(s.get("ms") or 0)
        r["errors"] += str(s.get("status") or "").upper() == "ERROR"
        r["_tool"] = r["_tool"] or not nm.startswith("subagent:")
    return {k: {kk: vv for kk, vv in v.items() if not kk.startswith("_")} | {"status": "failed" if v["errors"] else "succeeded"}
            for k, v in out.items()}


UC_SPANS_SQL = """SELECT name, status.code AS code, (end_time_unix_nano - start_time_unix_nano) / 1000000 AS ms
FROM IDENTIFIER(:t) WHERE trace_id = :tid ORDER BY start_time_unix_nano LIMIT 400"""


async def uc_preview_spans(x: Ctx, p: dict, a: dict, trace_id: str) -> list[dict]:
    """미리보기 트레이스가 UC 에 있으면 — ``<agent>__preview_otel_spans`` (부르는 사람 권한)."""
    from databricks.sdk.service.sql import StatementParameterListItem

    from backend.modules.conversations import slug

    s = get_state().settings
    table = f"{s.catalog}.{s.project_schema(p['key'])}.{slug(a['name'])}__preview_otel_spans"
    try:
        w = _user_ws(x)
        r = await asyncio.to_thread(w.statement_execution.execute_statement, statement=UC_SPANS_SQL,
                                    parameters=[StatementParameterListItem(name="t", value=table),
                                                StatementParameterListItem(name="tid", value=trace_id)],
                                    warehouse_id=os.environ.get("AS_WAREHOUSE_ID", ""), wait_timeout="30s")
    except Exception as e:  # noqa: BLE001
        log.info("UC preview spans %s unreadable: %s", table, type(e).__name__)
        return []
    if r.status and r.status.error:
        return []
    return [{"name": nm, "type": "", "ms": float(ms or 0), "status": "ERROR" if "ERROR" in str(code or "").upper() else "OK"}
            for nm, code, ms in ((r.result.data_array if r.result else None) or [])]


@router.get("/agents/{agent_id}/preview-trace/{trace_id}", operation_id="workflows_preview_trace")
async def preview_trace(agent_id: str, trace_id: str, x: Ctx = Depends(ctx)):
    """감독형 미리보기 뒤 — 대표 트레이스의 스팬에서 부른 구성원 · 걸린 시간 (캔버스 표시). 내 미리보기 트레이스만."""
    from backend.modules import observe as O

    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    raw = ((a.get("draft_spec") or {}).get("spec") or {}).get("workflow")
    if not raw:
        raise Problem(409, "NO_WORKFLOW", "아직 흐름이 없습니다")
    wf = _parse(raw)
    _, mids = supervisor_members(wf)
    names: dict[str, dict] = {}
    async with st.engine.connect() as conn:
        for n in wf.nodes:
            if n.id in mids and n.target and n.target.source in ("hub", "code"):
                try:
                    m = await repo.get_agent(conn, n.target.ref.removeprefix("hub://"))
                except Exception:  # noqa: BLE001
                    m = None
                names[n.id] = {"agent_name": (m or {}).get("name")}
            elif n.id in mids:
                names[n.id] = {}
    try:
        t = await asyncio.to_thread(O.GW.get_trace, trace_id)
    except Exception as e:  # noqa: BLE001 — UC trace location (런타임이 UC 로 쓰면) → 아래 표에서
        log.info("experiment trace %s unreadable (%s) — UC spans table", trace_id, type(e).__name__)
        t = None
    if t is None:
        spans = await uc_preview_spans(x, p, a, trace_id)
        if not spans:
            raise Problem(404, "TRACE_NOT_READY", "트레이스가 아직 기록되지 않았습니다 — 잠시 후 다시 시도하세요")
        return {"trace_id": trace_id, "members": member_spans(spans, names), "spans": len(spans), "source": "uc"}
    tags = t.info.tags or {}
    user = ((t.info.trace_metadata or {}).get("mlflow.trace.user") or "").lower()
    if str(tags.get("agent_studio.agent_id") or "").split("~")[0] != agent_id or (user and user != x.email.lower()):
        raise Problem(403, "TRACE_NOT_YOURS", "이 에이전트의 내 미리보기 트레이스가 아닙니다")
    spans = O.span_tree(t)
    return {"trace_id": trace_id, "members": member_spans(spans, names), "spans": len(spans), "source": "experiment",
            "ms": int(getattr(t.info, "execution_duration", None) or getattr(t.info, "execution_time_ms", 0) or 0)}


# ── batch · schedule (Lakeflow Jobs) ───────────────────────────────────────────────────────────────
async def _hub_urls(wf: Workflow) -> dict[str, dict]:
    """hub://<id> → {"url": agent app (or shared runtime), "agent_ref": "<id>@<semver>"} of the published version."""
    st = get_state()
    out: dict[str, dict] = {}
    async with st.engine.connect() as conn:
        for n in wf.nodes:
            t = n.target
            if n.kind != "agent" or not t or t.source not in ("hub", "code") or t.ref in ("", "self"):
                continue
            aid = t.ref.removeprefix("hub://")
            try:
                pl = await placement_any(conn, aid)
                v = await repo.get_version(conn, pl["agent_version_id"]) if pl else None
            except Exception:  # noqa: BLE001 — bad id → task fails with a clear message at run time
                v = None
            url = ((v or {}).get("compiled") or {}).get("app_url") or st.started.get("runtime_url") or ""
            out[f"hub://{aid}"] = {"url": url, "agent_ref": f"{aid}@{v['semver']}" if v else aid}
    return out


async def _model_service(p: dict) -> str:
    async with get_state().engine.connect() as conn:
        res = [r for r in await repo.project_resources(conn, p["id"]) if r["kind"] == "model_service"]
    return res[0]["natural_key"] if res else ""


def decision_dir(p: dict, a: dict) -> str:
    """사람 작업 요청 · 결정 파일 폴더 — the project's UC Volume (UC WRITE VOLUME decides who may answer)."""
    s = get_state().settings
    return f"/Volumes/{s.catalog}/{s.project_schema_prefix}{p['key'].replace('-', '_')}/artifacts/flows/{a['name']}"


def settings_for(wf: Workflow, *, a: dict, p: dict, root: str, agent_urls: dict[str, dict], owner: str = "",
                 model_service: str = "") -> dict:
    return compile_jobs.compile_workflow(
        wf, name=flow_job_name(p["key"], a["name"]), root=root, project=p["key"], agent_id=str(a["id"]),
        warehouse_id=os.environ.get("AS_WAREHOUSE_ID", ""), decision_dir=decision_dir(p, a),
        agent_urls=agent_urls, owner=owner, model_service=model_service)


def to_job_settings(d: dict):
    from databricks.sdk.service.jobs import JobSettings

    return JobSettings.from_dict(d)


@router.get("/agents/{agent_id}/job", operation_id="workflows_job")
async def get_job(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    name = flow_job_name(p["key"], a["name"])
    w = _jobs_client()
    j = await asyncio.to_thread(find_job, w, name)
    if j is None:
        return {"exists": False, "name": name}
    full = await asyncio.to_thread(w.jobs.get, job_id=j.job_id)  # list() leaves tasks out
    s = full.settings or j.settings
    return {"exists": True, "name": name, "job_id": j.job_id, "url": f"{w.config.host.rstrip('/')}/jobs/{j.job_id}",
            "tasks": len(s.tasks or []), "schedule": s.schedule.as_dict() if s.schedule else None,
            "trigger": s.trigger.as_dict() if s.trigger else None}


class JobIn(BaseModel):
    dry_run: bool = False


@router.post("/agents/{agent_id}/job", operation_id="workflows_job_upsert")
async def upsert_job(agent_id: str, body: JobIn, x: Ctx = Depends(ctx)):
    """Create (or reset) the flow's Lakeflow Job from the saved draft. Idempotent by name."""
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    raw = ((a.get("draft_spec") or {}).get("spec") or {}).get("workflow")
    if not raw:
        raise Problem(409, "NO_WORKFLOW", "아직 흐름이 없습니다")
    wf = _parse(raw)
    if wf.run.mode == "interactive":
        raise Problem(409, "NOT_BATCH", "실행 방식을 '배치 · 예약' 또는 '둘 다'로 바꾼 뒤 만드세요")
    errs = errors_of(check(wf))
    if errs:
        raise Problem(409, "WORKFLOW_HAS_ERRORS", "흐름에 고칠 곳이 있습니다", issues=errs)
    w = _jobs_client()
    root = await asyncio.to_thread(bundle_root, w)
    settings = settings_for(wf, a=a, p=p, root=root, agent_urls=await _hub_urls(wf),
                            model_service=await _model_service(p) or _model_of(a.get("draft_spec") or {}))
    if body.dry_run:
        return {"settings": settings}
    js = to_job_settings(settings)
    name = settings["name"]
    j = await asyncio.to_thread(find_job, w, name)
    try:
        if j is None:
            r = await asyncio.to_thread(lambda: w.jobs.create(**{k: getattr(js, k) for k in js.as_dict()}))  # same fields
            job_id, created = r.job_id, True
        else:
            await asyncio.to_thread(w.jobs.reset, job_id=j.job_id, new_settings=js)
            job_id, created = j.job_id, False
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "JOB_CREATE_FAILED", "배치 작업을 만들지 못했습니다", f"{type(e).__name__}: {str(e)[:400]}") from e
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent.workflow.job", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"job_id": job_id, "created": created, "tasks": len(settings["tasks"])})
    return {"job_id": job_id, "created": created, "name": name, "tasks": len(settings["tasks"]),
            "url": f"{w.config.host.rstrip('/')}/jobs/{job_id}"}


async def _job_or_404(agent_id: str, x: Ctx):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    w = _jobs_client()
    j = await asyncio.to_thread(find_job, w, flow_job_name(p["key"], a["name"]))
    if j is None:
        raise Problem(404, "NO_FLOW_JOB", "아직 배치 작업이 없습니다 — '배치 작업 만들기'를 먼저 누르세요")
    return w, j, a, p


class RunIn(BaseModel):
    input: str = Field(default="", max_length=8000)
    params: dict[str, str] = {}


@router.post("/agents/{agent_id}/runs", status_code=202, operation_id="workflows_run_now")
async def run_now(agent_id: str, body: RunIn, x: Ctx = Depends(ctx)):
    w, j, a, p = await _job_or_404(agent_id, x)
    import base64

    jp = {"input": body.input, "params_b64": base64.b64encode(json.dumps(body.params, ensure_ascii=False).encode()).decode()}
    jp |= {k: v for k, v in body.params.items() if re.match(r"^[a-z][a-z0-9_]{0,39}$", k)}
    r = await asyncio.to_thread(w.jobs.run_now, job_id=j.job_id, job_parameters=jp)
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent.workflow.run", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"job_id": j.job_id, "run_id": r.run_id})
    return {"run_id": r.run_id, "job_id": j.job_id}


@router.get("/agents/{agent_id}/runs", operation_id="workflows_runs")
async def runs(agent_id: str, limit: int = 20, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    w = _jobs_client()
    j = await asyncio.to_thread(find_job, w, flow_job_name(p["key"], a["name"]))
    if j is None:
        return {"items": [], "job": None}
    items = await asyncio.to_thread(lambda: list(w.jobs.list_runs(job_id=j.job_id, limit=min(max(limit, 1), 25))[:limit]))
    return {"items": [run_summary(r) for r in items], "job": {"job_id": j.job_id,
                                                              "url": f"{w.config.host.rstrip('/')}/jobs/{j.job_id}"}}


@router.get("/agents/{agent_id}/runs/{run_id}", operation_id="workflows_run")
async def run(agent_id: str, run_id: int, outputs: bool = True, x: Ctx = Depends(ctx)):
    w, j, a, p = await _job_or_404(agent_id, x)
    r = await asyncio.to_thread(w.jobs.get_run, run_id=run_id)
    if r.job_id != j.job_id:
        raise not_found("실행")
    outs: dict[str, dict] = {}
    if outputs:
        async def one(t):
            if t.run_id and task_state(t) in ("succeeded", "failed"):
                try:
                    o = await asyncio.to_thread(w.jobs.get_run_output, run_id=t.run_id)
                    d = parse_task_output(o.logs)
                    if o.error and "error" not in d:
                        d["error"] = o.error[:500]
                    outs[t.task_key] = d
                except Exception:  # noqa: BLE001 — output may lag termination by a few seconds
                    pass
        await asyncio.gather(*(one(t) for t in (r.tasks or [])[:60]))
    return run_detail(r, outs)


class RepairIn(BaseModel):
    failed_only: bool = True


@router.post("/agents/{agent_id}/runs/{run_id}/repair", operation_id="workflows_repair")
async def repair(agent_id: str, run_id: int, body: RepairIn, x: Ctx = Depends(ctx)):
    """Jobs repair — re-run failed tasks (and their dependents) in the same run."""
    w, j, a, p = await _job_or_404(agent_id, x)
    r = await asyncio.to_thread(w.jobs.get_run, run_id=run_id)
    if r.job_id != j.job_id:
        raise not_found("실행")
    if body.failed_only:
        rr = await asyncio.to_thread(w.jobs.repair_run, run_id=run_id, rerun_all_failed_tasks=True)
    else:
        rr = await asyncio.to_thread(w.jobs.repair_run, run_id=run_id, rerun_tasks=[t.task_key for t in r.tasks or []])
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent.workflow.repair", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"run_id": run_id})
    return {"run_id": run_id, "repair_id": getattr(rr, "repair_id", None)}


@router.post("/agents/{agent_id}/runs/{run_id}/cancel", operation_id="workflows_cancel")
async def cancel(agent_id: str, run_id: int, x: Ctx = Depends(ctx)):
    w, j, a, p = await _job_or_404(agent_id, x)
    r = await asyncio.to_thread(w.jobs.get_run, run_id=run_id)
    if r.job_id != j.job_id:
        raise not_found("실행")
    await asyncio.to_thread(w.jobs.cancel_run, run_id=run_id)
    return {"run_id": run_id, "state": "canceling"}



# ── 사람 작업 단계 (batch): request · decision files in the project's UC Volume, state from Jobs ─────────
def human_task_keys(wf: Workflow) -> set[str]:
    keys = set()
    for n in wf.nodes:
        if n.disabled:
            continue
        if n.kind == "approval":
            keys.add(n.id)
        elif n.approval and n.kind in ("agent", "tool"):
            keys.add(f"{n.id}__approve")
    return keys


def _read_json(w, path: str) -> dict | None:
    try:
        return json.loads(w.files.download(path).contents.read().decode())
    except Exception:  # noqa: BLE001 — not written yet
        return None


async def _waiting_tasks(x: Ctx, a: dict, p: dict, wf: Workflow) -> list[dict]:
    from platform_core.identity import user_client_from

    keys = human_task_keys(wf)
    if not keys:
        return []
    w = _jobs_client()
    j = await asyncio.to_thread(find_job, w, flow_job_name(p["key"], a["name"]))
    if j is None:
        return []
    runs_ = await asyncio.to_thread(lambda: list(w.jobs.list_runs(job_id=j.job_id, active_only=True, limit=25)))
    uw = user_client_from(x.caller) if x.caller.user_token else None
    base = decision_dir(p, a)
    out = []
    for r in runs_:
        full = await asyncio.to_thread(w.jobs.get_run, run_id=r.run_id)
        for t in full.tasks or []:
            nid, extra = node_of_task(t.task_key)
            if t.task_key not in keys or task_state(t) != "running":
                continue
            req = await asyncio.to_thread(_read_json, uw, f"{base}/{r.run_id}/{t.task_key}.request.json") if uw else None
            if req is None:
                continue  # the task has not asked yet (or the caller cannot read the project volume)
            n = wf.node(nid)
            out.append({"agent_id": str(a["id"]), "agent": a["display_name"], "project_key": p["key"], "run_id": r.run_id,
                        "task_key": t.task_key, "node": nid, "name": (n.name if n else nid) or nid,
                        "task": req.get("task", "approve"), "choices": req.get("choices") or [],
                        "message": req.get("message", ""), "approvers": req.get("approvers") or [],
                        "requested_at": req.get("requested_at"), "can_decide": can_decide(x, p, req.get("approvers") or [])})
    return out


def can_decide(x: Ctx, p: dict, approvers: list[str]) -> bool:
    from backend.deps import project_roles

    if approvers:
        return x.is_admin or bool(set(approvers) & set(x.groups))
    return bool(project_roles(x, p) & {"owners", "developers", "admin"})


@router.get("/agents/{agent_id}/human-tasks", operation_id="workflows_human_tasks")
async def human_tasks(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    raw = ((a.get("draft_spec") or {}).get("spec") or {}).get("workflow")
    return {"items": await _waiting_tasks(x, a, p, _parse(raw)) if raw else []}


async def pending_human_tasks(x: Ctx) -> list[dict]:
    """작업함 source: waiting 사람 작업 steps of flows in the caller's projects (Jobs = state, volume = request)."""
    from backend.deps import project_roles

    st = get_state()
    out: list[dict] = []
    async with st.engine.connect() as conn:
        agents_ = await repo.list_agents(conn)
        projects = {pr["key"]: pr for pr in await repo.list_projects(conn)}
    for a in agents_:
        raw = ((a.get("draft_spec") or {}).get("spec") or {}).get("workflow")
        p = projects.get(a.get("project_key"))
        if not raw or p is None or not project_roles(x, p):
            continue
        try:
            wf = Workflow.model_validate(raw)
            if wf.run.mode == "interactive" or not human_task_keys(wf):
                continue
            out += [t for t in await _waiting_tasks(x, a, p, wf) if t["can_decide"]]
        except Exception as e:  # noqa: BLE001 — one broken flow does not hide the others
            log.warning("human tasks of %s: %s", a.get("id"), type(e).__name__)
    return out


@router.get("/human-tasks", operation_id="workflows_my_human_tasks")
async def my_human_tasks(x: Ctx = Depends(ctx)):
    return {"items": await pending_human_tasks(x)}


class DecideIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    value: str = Field(default="", max_length=4000)
    comment: str = Field(default="", max_length=1000)


@router.post("/agents/{agent_id}/runs/{run_id}/tasks/{task_key}/decide", operation_id="workflows_decide")
async def decide(agent_id: str, run_id: int, task_key: str, body: DecideIn, x: Ctx = Depends(ctx)):
    """Write the decision file with the deciding user's own token — UC WRITE VOLUME is the native permission gate."""
    import io

    from platform_core.identity import user_client_from

    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행이 꺼져 있어 결정할 수 없습니다")
    st = get_state()
    async with st.engine.connect() as conn:
        a = await repo.get_agent(conn, agent_id)
        if a is None:
            raise not_found("에이전트")
        p = await repo.get_project(conn, a["project_key"])
    uw = user_client_from(x.caller)
    path = f"{decision_dir(p, a)}/{run_id}/{task_key}"
    req = await asyncio.to_thread(_read_json, uw, f"{path}.request.json")
    if req is None:
        raise not_found("사람 작업")
    if not can_decide(x, p, req.get("approvers") or []):
        raise Problem(403, "NOT_APPROVER", "이 작업을 결정할 담당이 아닙니다")
    if body.decision == "approve" and req.get("task") == "choose" and body.value not in (req.get("choices") or []):
        raise Problem(400, "BAD_CHOICE", "고를 항목 중 하나를 고르세요")
    if body.decision == "approve" and req.get("task") == "input" and not body.value.strip():
        raise Problem(400, "EMPTY_VALUE", "답을 입력하세요")
    d = {"decision": body.decision, "value": body.value, "comment": body.comment, "by": x.email, "at": int(_time.time())}
    try:
        await asyncio.to_thread(uw.files.upload, f"{path}.decision.json",
                                io.BytesIO(json.dumps(d, ensure_ascii=False).encode()), overwrite=True)
    except Exception as e:  # noqa: BLE001
        raise Problem(403, "VOLUME_WRITE_DENIED", "결정을 기록할 권한이 없습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent.workflow.decide", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"run_id": run_id, "task_key": task_key, "decision": body.decision})
    return {"ok": True, "decision": body.decision}


# ── 구성원 · 부르는 방식 (T190J) ─────────────────────────────────────────────────────────────────────
def _tool_names(spec: dict) -> list[str]:
    out = []
    for t in ((spec or {}).get("spec") or {}).get("tools") or []:
        out.append(t.get("description") or t.get("function") or t.get("service") or t.get("id"))
    return [str(o) for o in out if o][:8]


def _model_of(spec: dict) -> str:
    m = ((spec or {}).get("spec") or {}).get("model") or {}
    return m.get("endpoint") or m.get("service") or ""


def iso(v: Any) -> str | None:
    return v.isoformat() if hasattr(v, "isoformat") else (str(v) if v else None)


async def _lead_published_at(agent_id: str) -> str | None:
    async with get_state().engine.connect() as conn:
        for a in await repo.published_agents_any(conn):
            if str(a["id"]) == agent_id and not str(a.get("runtime_id") or "").endswith("~preview"):
                return iso(a.get("published_at"))
    return None


async def _enrich(x: Ctx, ms: list[dict], self_id: str) -> list[dict]:
    """Member rows for the cards — 하는 일 · 쓰는 도구 · 모델 · 상태 from the published version (or the draft)."""
    from backend.modules.hub import can_use

    st = get_state()
    async with st.engine.connect() as conn:
        pub = {}
        for a in await repo.published_agents_any(conn):
            pub.setdefault(str(a["id"]), a)
        out = []
        for m in ms:
            r = dict(m)
            ref = m.get("ref") or ""
            r["kind_label"] = members.SOURCE_LABEL.get(m.get("source") or "hub", "사내 에이전트")
            if ref.startswith("hub://"):
                aid = ref.removeprefix("hub://")
                a = pub.get(aid)
                if a is not None:
                    r |= {"status": "게시됨", "semver": a.get("semver"), "description": a.get("description") or "",
                          "tools": _tool_names(a.get("spec") or {}), "model": _model_of(a.get("spec") or {}),
                          "project_key": a.get("project_key"), "usable": can_use(x, a.get("allowed_groups")),
                          "agent_id": aid, "published_at": iso(a.get("published_at"))}
                else:
                    try:
                        d = await repo.get_agent(conn, aid)
                    except Exception:  # noqa: BLE001
                        d = None
                    if d is not None:
                        r |= {"status": "초안 — 게시 전", "description": d.get("description") or "",
                              "tools": _tool_names(d.get("draft_spec") or {}), "model": _model_of(d.get("draft_spec") or {}),
                              "project_key": d.get("project_key"), "kind_label": members.SOURCE_LABEL["draft"],
                              "agent_id": aid, "draft": True, "usable": True}
                    else:
                        r |= {"status": "찾을 수 없음", "usable": False}
                if aid == self_id:
                    r["status"] = "자기 자신은 넣을 수 없습니다"
            elif m.get("source") == "genie":
                r |= {"status": "연결됨", "description": r.get("description") or "데이터 질문을 말로 받아 SQL 로 답함",
                      "tools": ["Genie 에이전트"], "model": "Genie"}
            else:
                r |= {"status": "연결됨", "tools": [], "model": "상대 플랫폼"}
            out.append(r)
    return out


async def _members_view(x: Ctx, a: dict, p: dict) -> dict:
    spec = ((a.get("draft_spec") or {}).get("spec") or {})
    wf = spec.get("workflow")
    ms = await _enrich(x, members.members_of(spec), str(a["id"]))
    lead = {"name": a["display_name"], "description": a.get("description") or "", "tools": [
        str(t.get("description") or t.get("function") or t.get("service") or t.get("id"))
        for t in spec.get("tools") or [] if t.get("kind") not in ("a2a", "genie_agent")][:8],
        "model": _model_of(a.get("draft_spec") or {})}
    designed = bool(wf) and wf.get("pattern") in ("custom", "react")
    lead_pub = await _lead_published_at(str(a["id"]))
    alerts = version_alerts(ms, lead_pub) + [
        {"kind": "draft", "member": m["id"], "name": m["name"],
         "text": f"{m['name']} — 게시 전 구성원 · 먼저 게시해야 대표 게시본이 부를 수 있습니다"} for m in ms if m.get("draft")]
    return {"pattern": (wf or {}).get("pattern") if wf else None, "designed": designed, "rule": members.rule_text(wf),
            "members": ms, "lead": lead | {"published_at": lead_pub}, "alerts": alerts, "has_flow": bool(wf), "mode": ((wf or {}).get("run") or {}).get("mode", "interactive"),
            "call_patterns": members.CALL_PATTERNS}


@router.get("/agents/{agent_id}/members", operation_id="workflows_members")
async def get_members(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    return await _members_view(x, a, p)


class MemberIn(BaseModel):
    id: str | None = None
    source: str = Field(default="hub", pattern="^(hub|code|genie|a2a)$")
    ref: str = Field(min_length=1, max_length=500)
    name: str = Field(default="", max_length=200)
    when: str = Field(default="", max_length=500)
    on: bool = True


class MembersIn(BaseModel):
    pattern: str = Field(pattern="^(supervisor|handoff|sequential|parallel|review_loop|custom|react)$")
    members: list[MemberIn] = Field(default=[], max_length=20)
    rebuild: bool = False  # True = 부르는 방식을 바꿔 그 모양으로 다시 놓기


def apply_members(spec: dict, body: MembersIn, self_id: str) -> Workflow:
    """Members list → spec.workflow (+ 감독형 fold into spec.tools). Pure (tests call it)."""
    prev = spec.get("workflow")
    taken: set[str] = {"start", "finish", "lead", "triage", "fan", "merge", "repeat", "lead_review"}
    prev_ids = {n["id"] for n in (prev or {}).get("nodes") or []} - {m.id for m in body.members if m.id}
    taken |= prev_ids
    ms = []
    for m in body.members:
        if m.ref.removeprefix("hub://") == self_id:
            raise Problem(400, "SELF_MEMBER", "자기 자신을 서브에이전트로 넣을 수 없습니다")
        d = m.model_dump()
        d["id"] = m.id if m.id and re.match(r"^[a-z][a-z0-9_]{0,39}$", m.id) and m.id not in taken else \
            members.slug_id(m.name, taken, m.ref)
        taken.add(d["id"])
        ms.append(d)
    if len({m["ref"] for m in ms}) != len(ms):
        raise Problem(400, "DUPLICATE_MEMBER", "같은 에이전트가 두 번 들어 있습니다")
    same = prev and prev.get("pattern") == body.pattern and not body.rebuild
    if body.pattern in ("custom", "react") or same:
        raw = members.sync(prev or patterns.build("custom" if body.pattern == "custom" else "react"), ms)
    else:
        raw = members.build(body.pattern, ms, base=prev)
    wf = _parse(raw)
    members.unfold_member_tools(spec, {m["id"] for m in ms} | {n["id"] for n in (prev or {}).get("nodes") or []},
                                {m["ref"] for m in ms})
    fold_supervisor(spec, wf, prev)
    spec["workflow"] = wf.dump()
    return wf


@router.put("/agents/{agent_id}/members", operation_id="workflows_members_save")
async def save_members(agent_id: str, body: MembersIn, x: Ctx = Depends(ctx)):
    from backend.modules.builder import _validated

    st = get_state()
    async with st.engine.begin() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
        draft = json.loads(json.dumps(a.get("draft_spec") or {}))
        spec = draft.setdefault("spec", {})
        wf = apply_members(spec, body, str(a["id"]))
        await repo.save_draft(conn, agent_id, draft)
        await audit.record(conn, actor=x.email, action="agent.members.save", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"pattern": body.pattern, "members": len(body.members)})
        a = {**a, "draft_spec": draft}
    return await _members_view(x, a, p) | _view(wf) | {"validation": _validated(draft)}


# ── LangGraph 코드 내보내기 · 가져오기 ───────────────────────────────────────────────────────────────
@router.get("/agents/{agent_id}/export", operation_id="workflows_export")
async def export_flow(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    raw = ((a.get("draft_spec") or {}).get("spec") or {}).get("workflow")
    if not raw:
        raise Problem(409, "NO_WORKFLOW", "아직 흐름이 없습니다")
    wf = _parse(raw)
    instr = ((a.get("draft_spec") or {}).get("spec") or {}).get("instructions") or {}
    code = langgraph_io.export_code(wf, agent_name=a["name"], display_name=a["display_name"],
                                    model_service=await _model_service(p) or _model_of(a.get("draft_spec") or {}),
                                    instructions=(instr.get("text") or "") if isinstance(instr, dict) else str(instr),
                                    agent_urls=await _hub_urls(wf))
    files = langgraph_io.project_files(wf, code, agent_name=a["name"])
    return {"files": files, "entry": "agent/flow_graph.py", "lines": code.count("\n") + 1,
            "cli": [f"agentbricks init --framework langgraph {a['name']}", "agentbricks dev", "agentbricks deploy"]}


@router.get("/agents/{agent_id}/export.zip", operation_id="workflows_export_zip")
async def export_zip(agent_id: str, x: Ctx = Depends(ctx)):
    import io
    import zipfile

    from fastapi.responses import Response

    d = await export_flow(agent_id, x)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path, text in d["files"].items():
            z.writestr(path, text)
    name = re.sub(r"[^a-zA-Z0-9_-]", "-", d["cli"][0].split()[-1]) + "-flow.zip"
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


class ImportIn(BaseModel):
    code: str = Field(min_length=1, max_length=200_000)
    apply: bool = False


@router.post("/agents/{agent_id}/import", operation_id="workflows_import")
async def import_flow(agent_id: str, body: ImportIn, x: Ctx = Depends(ctx)):
    """LangGraph source → flow (read with ast, never executed). apply=False = 미리 보기만."""
    try:
        res = langgraph_io.import_code(body.code)
    except ValueError as e:
        raise Problem(400, "IMPORT_FAILED", "LangGraph 코드를 읽지 못했습니다", str(e)) from e
    wf = _parse(res["workflow"])
    out = _view(wf) | {"notes": res["notes"], "lossless": res["lossless"],
                       "summary": {"nodes": len([n for n in wf.nodes if n.kind not in ("input", "output")]),
                                   "edges": len(wf.edges), "state": len(wf.state), "max_steps": wf.max_steps}}
    if body.apply:
        saved = await save_flow(agent_id, SaveIn(workflow=wf.dump()), x)
        out |= {"saved": True, "validation": saved.get("validation")}
    return out


# ── 말로 흐름 고치기 (T190J2) ───────────────────────────────────────────────────────────────────────
class NlEditIn(BaseModel):
    text: str = Field(min_length=2, max_length=1000)
    workflow: dict  # 지금 캔버스 (저장 전 그림 그대로)


@router.post("/agents/{agent_id}/nl-edit", operation_id="workflows_nl_edit")
async def nl_edit_flow(agent_id: str, body: NlEditIn, x: Ctx = Depends(ctx)):
    """문장 → 변경 제안: 과제 모델(Unity AI Gateway, 부르는 사람 권한)이 ops 를 만들고, 셸이 적용한 흐름 · 차이를
    돌려줌. 저장하지 않음 — 화면이 미리 보기 차이를 보여 준 뒤 '적용'하면 디자이너 자동 저장으로 들어감."""
    from . import nl_edit as NL

    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    base = _parse(body.workflow).dump()
    cands = (await candidates(agent_id, body.text, "", x))["items"]
    for m in members.members_of({"workflow": base, "tools": []}):  # 지금 구성원도 후보 (이름으로 가리킬 수 있게)
        if m["ref"] and not any(c["ref"] == m["ref"] for c in cands):
            cands.insert(0, {"source": m["source"], "ref": m["ref"], "name": m["name"]})
    svc = await _model_service(p) or _model_of(a.get("draft_spec") or {})
    how, note = "model", None
    try:
        if not svc or not x.caller.user_token:
            raise RuntimeError("과제 모델 서비스가 없습니다")
        r = await _gateway_chat(x, {"model": svc, "messages": NL.prompt(body.text, base, cands), "max_tokens": 1500})
        ans = NL.parse_answer(_content(((r.get("choices") or [{}])[0].get("message") or {})))
    except Exception as e:  # noqa: BLE001 — no model · bad JSON → the one sentence shape we can read without a model
        how, note = "rule", f"모델 제안을 받지 못해 문장 모양으로 읽었습니다 ({type(e).__name__})"
        ans = NL.rule_ops(body.text, base, cands)
    if not ans["ops"]:
        return {"ok": False, "how": how, "summary": ans.get("summary") or "",
                "message": "바꿀 곳을 찾지 못했습니다 — \"○○ 는 △△ 에게 넘겨 줘\" · \"검토 단계를 끝 앞에 넣어 줘\" 처럼 써 주세요",
                "note": note}
    new, notes = NL.apply_ops(base, ans["ops"], cands)
    try:
        wf = Workflow.model_validate(new)
    except ValidationError as e:
        return {"ok": False, "how": how, "summary": ans["summary"], "note": note,
                "message": "제안을 흐름으로 만들지 못했습니다 — 문장을 바꿔 다시 시도하세요",
                "errors": [er.get("msg", "") for er in e.errors()][:5]}
    d = NL.diff(base, wf.dump())
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent.workflow.nl_edit", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"how": how, "ops": len(ans["ops"]), "text": body.text[:200]})
    return {"ok": not NL.empty(d), "how": how, "summary": ans["summary"], "ops": ans["ops"], "notes": notes, "note": note,
            "diff": d, "workflow": wf.dump(), "issues": check(wf),
            "message": None if not NL.empty(d) else "제안이 지금 흐름과 같습니다"}


# ── 내 부품 (저장한 노드 묶음) — 과제 UC 볼륨 파일, 부르는 사람 권한 ─────────────────────────────────────
PART_NAME = re.compile(r"^[^/\\\x00]{1,60}$")


def parts_dir(project_key: str) -> str:
    s = get_state().settings
    return f"/Volumes/{s.catalog}/{s.project_schema_prefix}{project_key.replace('-', '_')}/artifacts/flow_parts"


def part_slug(name: str) -> str:
    b = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")[:40] or "part"
    return f"{b}-{uuid.uuid4().hex[:6]}"


def part_of(flow: dict, ids: list[str]) -> dict:
    """노드 묶음 = 고른 노드 + 그 사이 연결 (시작 · 끝 제외). 위치는 묶음 왼쪽 위 기준으로."""
    keep = [n for n in flow.get("nodes") or [] if n["id"] in set(ids) and n["kind"] not in ("input", "output")]
    if not keep:
        raise Problem(400, "PART_EMPTY", "묶을 노드를 하나 이상 고르세요 (시작 · 끝 제외)")
    kid = {n["id"] for n in keep}
    x0 = min((n.get("ui") or {}).get("x", 0) for n in keep)
    y0 = min((n.get("ui") or {}).get("y", 0) for n in keep)
    nodes = []
    for n in keep:
        c = json.loads(json.dumps(n))
        c["ui"] = {"x": (n.get("ui") or {}).get("x", 0) - x0, "y": (n.get("ui") or {}).get("y", 0) - y0}
        c.pop("disabled", None)
        if c.get("loop"):
            c["loop"]["body"] = [b for b in c["loop"].get("body") or [] if b in kid]
        nodes.append(c)
    edges = [e for e in flow.get("edges") or [] if e["from"] in kid and e["to"] in kid]
    return {"nodes": nodes, "edges": edges}


class PartIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    description: str = Field(default="", max_length=300)
    workflow: dict
    nodes: list[str] = Field(min_length=1, max_length=30)


def _user_ws(x: Ctx):
    from platform_core.identity import user_client_from

    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행이 꺼져 있어 과제 볼륨을 쓸 수 없습니다")
    return user_client_from(x.caller)


@router.get("/projects/{key}/parts", operation_id="workflows_parts")
async def list_parts(key: str, x: Ctx = Depends(ctx)):
    """과제 안에서 함께 쓰는 내 부품 — 과제 볼륨 artifacts/flow_parts/*.json (UC READ VOLUME 이 볼 수 있는 사람을 정함)."""
    w = _user_ws(x)
    d = parts_dir(key)

    def ls() -> list[dict]:
        out = []
        try:
            entries = list(w.files.list_directory_contents(d))
        except Exception as e:  # noqa: BLE001 — not created yet = no parts
            if "NOT_FOUND" in str(e).upper() or "404" in str(e) or "does not exist" in str(e).lower():
                return []
            raise
        for ent in entries[:100]:
            if not str(ent.name or "").endswith(".json"):
                continue
            try:
                doc = json.loads(w.files.download(ent.path).contents.read().decode("utf-8"))
            except Exception:  # noqa: BLE001 — a broken file is skipped
                continue
            out.append({"id": ent.name.removesuffix(".json"), "name": doc.get("name") or ent.name,
                        "description": doc.get("description") or "", "by": doc.get("by"), "at": doc.get("at"),
                        "nodes": doc.get("nodes") or [], "edges": doc.get("edges") or []})
        return sorted(out, key=lambda r: r.get("at") or "", reverse=True)

    try:
        items = await asyncio.to_thread(ls)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "PARTS_READ_FAILED", "내 부품을 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    return {"items": items, "where": d}


@router.post("/agents/{agent_id}/parts", status_code=201, operation_id="workflows_part_save")
async def save_part(agent_id: str, body: PartIn, x: Ctx = Depends(ctx)):
    import io

    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    if not PART_NAME.match(body.name.strip()):
        raise Problem(400, "PART_NAME", "부품 이름이 올바르지 않습니다")
    grp = part_of(_parse(body.workflow).dump(), body.nodes)
    doc = {"name": body.name.strip(), "description": body.description, "by": x.email, "from_agent": str(a["id"]),
           "at": _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()), **grp}
    pid = part_slug(body.name)
    path = f"{parts_dir(p['key'])}/{pid}.json"
    w = _user_ws(x)
    try:
        await asyncio.to_thread(w.files.upload, path, io.BytesIO(json.dumps(doc, ensure_ascii=False, indent=1).encode()),
                                overwrite=False)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "PART_SAVE_FAILED", "부품을 저장하지 못했습니다 — 과제 볼륨 쓰기 권한(개발자 · 오너)을 확인하세요",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent.workflow.part.save", target_type="agent", target_id=agent_id,
                           project_id=p["id"], detail={"part": pid, "nodes": len(grp["nodes"])})
    return {"id": pid, **doc}


@router.delete("/projects/{key}/parts/{part_id}", operation_id="workflows_part_delete")
async def delete_part(key: str, part_id: str, x: Ctx = Depends(ctx)):
    if not re.match(r"^[a-z0-9_-]{1,60}$", part_id):
        raise Problem(400, "PART_ID", "부품 이름표가 올바르지 않습니다")
    w = _user_ws(x)
    try:
        await asyncio.to_thread(w.files.delete, f"{parts_dir(key)}/{part_id}.json")
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "PART_DELETE_FAILED", "부품을 지우지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    return {"ok": True}


# ── 구성원 알림 — 새 버전 · 실패율 (T190J2) ──────────────────────────────────────────────────────────
FAIL_RATE_ALERT = 0.03  # 목업 '실패율 3% 넘음'
FAIL_MIN_CALLS = 5


def version_alerts(ms: list[dict], lead_published_at: Any, now_s: float | None = None) -> list[dict]:
    """구성원 새 버전 — 대표 게시 뒤(게시본이 없으면 최근 7일 안) 다시 게시된 구성원. 흐름은 버전을 고정하지 않아
    대화에서 바로 새 버전을 부름 → 미리보기로 다시 확인하라는 알림."""
    def ts(v: Any) -> float | None:
        if v is None or v == "":
            return None
        if isinstance(v, str):
            from datetime import datetime

            return datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp()
        return v.timestamp() if hasattr(v, "timestamp") else float(v)

    lead_t = ts(lead_published_at)
    now = now_s if now_s is not None else _time.time()
    out = []
    for m in ms:
        t = ts(m.get("published_at"))
        if t is None or m.get("draft"):
            continue
        if (lead_t is not None and t > lead_t) or (lead_t is None and now - t < 7 * 86400):
            day = _time.strftime("%m-%d", _time.localtime(t))
            out.append({"kind": "new_version", "member": m.get("id"), "name": m.get("name"), "semver": m.get("semver"),
                        "text": f"{m.get('name')} 새 버전 {m.get('semver') or ''} 게시 ({day}) — "
                                + ("대표 게시 뒤 바뀜 · " if lead_t is not None else "")
                                + "버전을 고정하지 않아 대화에서 바로 새 버전을 부릅니다 · 미리보기로 다시 확인하세요"})
    return out


def failure_alerts(health: dict[str, dict], names: dict[str, str]) -> list[dict]:
    out = []
    for nid, h in health.items():
        if h.get("calls", 0) >= FAIL_MIN_CALLS and h.get("rate", 0) > FAIL_RATE_ALERT:
            out.append({"kind": "failure_rate", "member": nid, "name": names.get(nid, nid), "rate": h["rate"],
                        "text": f"{names.get(nid, nid)} — 최근 7일 실패율 {h['rate'] * 100:.1f}% "
                                f"({h['errors']}/{h['calls']}회) · 시간 제한 · 실패 시 동작을 확인하세요"})
    return out


SPAN_HEALTH_SQL = """
SELECT name, count(*) AS calls, sum(CASE WHEN upper(cast(status.code AS STRING)) LIKE '%ERROR%' THEN 1 ELSE 0 END) AS errors
FROM IDENTIFIER(:spans)
WHERE start_time_unix_nano >= (unix_timestamp() - 7 * 86400) * 1000000000 AND name IN ({names})
GROUP BY name
"""


async def member_health(x: Ctx, a: dict, p: dict, member_ids: list[str]) -> tuple[dict[str, dict], str]:
    """구성원 호출 실패율 — 대표 게시본의 UC 트레이스 스팬 표(``…_otel_spans``)에서 구성원 도구 스팬 (부르는 사람 권한).
    → ({node id: {calls, errors, rate}}, 출처 글)."""
    from sqlalchemy import desc, select

    from platform_core.schema import agent_versions

    async with get_state().engine.connect() as conn:
        r = (await conn.execute(select(agent_versions.c.compiled).where(agent_versions.c.agent_id == a["id"])
                                .where(agent_versions.c.status == "published")
                                .order_by(desc(agent_versions.c.created_at)).limit(1))).first()
    tables = list(((r[0] if r else None) or {}).get("trace_tables") or [])
    spans = next((t for t in tables if t.endswith("_otel_spans")), None)
    if not spans:
        return {}, "대표 게시본의 UC 트레이스 표가 없어 실패율을 셀 수 없습니다 (에이전트 앱으로 게시하면 셉니다)"
    names = {f"ask_{i}": i for i in member_ids} | {i: i for i in member_ids}
    keys = list(names)
    from platform_core.identity import user_client_from
    from databricks.sdk.service.sql import StatementParameterListItem

    w = user_client_from(x.caller)
    sql = SPAN_HEALTH_SQL.format(names=", ".join(f":n{i}" for i in range(len(keys))))
    ps = [StatementParameterListItem(name="spans", value=spans)] + \
        [StatementParameterListItem(name=f"n{i}", value=k) for i, k in enumerate(keys)]
    res = await asyncio.to_thread(w.statement_execution.execute_statement, statement=sql, parameters=ps,
                                  warehouse_id=os.environ.get("AS_WAREHOUSE_ID", ""), wait_timeout="30s")
    if res.status and res.status.error:
        return {}, f"트레이스 표를 읽지 못했습니다 — {str(res.status.error.message or '')[:160]}"
    out: dict[str, dict] = {}
    for name, calls, errors in (res.result.data_array if res.result else None) or []:
        nid = names.get(name)
        if not nid:
            continue
        h = out.setdefault(nid, {"calls": 0, "errors": 0})
        h["calls"] += int(calls or 0)
        h["errors"] += int(errors or 0)
    for h in out.values():
        h["rate"] = round(h["errors"] / h["calls"], 4) if h["calls"] else 0
    return out, f"UC 트레이스 {spans} · 최근 7일"


@router.get("/agents/{agent_id}/members/health", operation_id="workflows_members_health")
async def members_health(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    ms = members.members_of(((a.get("draft_spec") or {}).get("spec") or {}))
    names = {m["id"]: m["name"] for m in ms}
    try:
        health, src = await member_health(x, a, p, list(names))
    except Exception as e:  # noqa: BLE001 — health is a hint; the tab still works
        health, src = {}, f"실패율을 읽지 못했습니다 ({type(e).__name__})"
    return {"health": health, "source": src, "alerts": failure_alerts(health, names)}


# ── 코드 프로젝트에 얹기 (워크스페이스 폴더, 부르는 사람 권한) ──────────────────────────────────────────
class ToWorkspaceIn(BaseModel):
    path: str = Field(min_length=3, max_length=400, pattern=r"^/(Users|Workspace|Repos)/")
    overlay: bool = True  # True = 코드로 만들기(LangGraph) 프로젝트 폴더에 얹기, False = 흐름 파일만 새 폴더에


@router.post("/agents/{agent_id}/export/workspace", operation_id="workflows_export_workspace")
async def export_workspace(agent_id: str, body: ToWorkspaceIn, x: Ctx = Depends(ctx)):
    """내보낸 LangGraph 흐름을 워크스페이스 폴더에 씀. overlay=True 면 코드 프로젝트의 agent/agent.py 를 한 곳 고쳐
    create_agent_graph 가 흐름 그래프를 돌려주게 함 (멱등). 부르는 사람 권한 — 그 폴더에 쓸 수 있어야 함."""
    import io

    from databricks.sdk.service.workspace import ImportFormat

    from . import overlay as OV

    d = await export_flow(agent_id, x)
    w = _user_ws(x)
    root = body.path.rstrip("/")

    def read(rel: str) -> str | None:
        try:
            return w.workspace.download(f"{root}/{rel}").read().decode("utf-8")
        except Exception:  # noqa: BLE001 — not there
            return None

    have = {rel: t for rel in ["agent/agent.py", *d["files"]] if (t := await asyncio.to_thread(read, rel)) is not None}
    current = have.get("agent/agent.py")
    if body.overlay:
        if current is None:
            raise Problem(404, "NOT_A_CODE_PROJECT", "그 폴더에 agent/agent.py 가 없습니다 — 코드로 만들기(LangGraph)로 "
                                                       "만든 프로젝트 폴더를 고르거나 '흐름 파일만 저장'을 쓰세요")
        try:
            files, done = OV.overlay(have, d["files"])
        except OV.OverlayError as e:
            raise Problem(409, "OVERLAY_FAILED", str(e)) from e
    else:
        files = {k: v for k, v in d["files"].items() if have.get(k) != v}
        done = [f"{k} — {'바꿈' if k in have else '새로'}" for k in files]

    def write() -> None:
        w.workspace.mkdirs(root)
        for rel, text in files.items():
            if "/" in rel:
                w.workspace.mkdirs(f"{root}/{rel.rsplit('/', 1)[0]}")
            w.workspace.upload(f"{root}/{rel}", io.BytesIO(text.encode("utf-8")), format=ImportFormat.AUTO, overwrite=True)

    try:
        await asyncio.to_thread(write)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "WORKSPACE_WRITE_FAILED", "워크스페이스 폴더에 쓰지 못했습니다 — 그 폴더 쓰기 권한을 확인하세요",
                      f"{type(e).__name__}: {str(e)[:300]}") from e
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _builder_agent(conn, x, agent_id)
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="agent.workflow.export.workspace", target_type="agent",
                           target_id=agent_id, project_id=p["id"], detail={"path": root, "overlay": body.overlay,
                                                                           "files": sorted(files)})
    from backend.modules.skills import workspace_url

    return {"path": root, "written": sorted(files), "changes": done or ["바뀐 것 없음 — 이미 같은 흐름이 얹혀 있습니다"], "overlay": body.overlay,
            "url": workspace_url(f"/#workspace{root}"), "cli": ["agentbricks dev", "agentbricks deploy"]}
