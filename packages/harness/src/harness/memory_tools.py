"""Long-term memory for the shared harness — Databricks Agent Memory (managed, Lakebase-backed).

Spec ``memory`` decides what happens (``agent_spec.v1.Memory``):
- ``session``   — conversation continues across turns (the runtime's session store checkpointer; not here)
- ``long_term`` — ``off`` · ``per_user`` (actor = the caller's verified email) · ``per_team`` (actor = team key)
- ``retention_days`` — enforced by the ``memory_purge`` job (no TTL in the API)

Isolation rules (Agent Memory: ``actor_id`` is NOT an access boundary — anyone with store access reads every actor):
- the store is read/written with the **runtime's app identity** only; users get no store permission
- ``actor_id`` is fixed by harness code from the verified caller — the model never supplies it
- one store per project or per data class (the shell's memory rules resolve which store a plan uses)

The model sees two tools: ``remember`` (save a fact · preference · decision) and ``recall`` (search memory);
``recall_context`` can also prepend the top matches to the turn (``auto_recall``).
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

STORE_RE = re.compile(r"^memory-stores/[a-z][a-z0-9-]{1,55}$")
MAX_CONTENT = 2000
SECRET_RE = [re.compile(p) for p in (r"\bdapi[0-9a-f]{32}\b", r"\bAKIA[0-9A-Z]{16}\b", r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
                                     r"\bxox[abpr]-[0-9A-Za-z-]{10,}", r"(?i)\b(password|passwd|비밀번호)\s*[:=]\s*\S{4,}")]


@dataclass(frozen=True)
class MemoryConfig:
    store: str | None
    long_term: str = "off"  # off | per_user | per_team
    team_key: str | None = None  # per_team actor (e.g. the project key)
    auto_recall: bool = True
    recall_limit: int = 5

    @property
    def enabled(self) -> bool:
        return self.long_term in ("per_user", "per_team") and bool(self.store)

    @classmethod
    def from_plan(cls, memory: dict | None, project_key: str = "") -> MemoryConfig:
        """``plan.memory`` = Spec memory + the store resolved at publish (``{"long_term", "store", "team_key"}``)."""
        m = memory or {}
        store = m.get("store")
        if store and not STORE_RE.match(store):
            raise ValueError(f"invalid memory store {store!r}")
        return cls(store=store, long_term=m.get("long_term", "off"), team_key=m.get("team_key") or project_key or None,
                   auto_recall=bool(m.get("auto_recall", True)), recall_limit=int(m.get("recall_limit", 5)))


def actor_for(cfg: MemoryConfig, email: str) -> str:
    """Verified identity → actor. Refuse rather than fall back to a shared actor."""
    if cfg.long_term == "per_team":
        if not cfg.team_key:
            raise PermissionError("per_team memory needs a team key")
        return f"team:{cfg.team_key}"
    if not email or "@" not in email:
        raise PermissionError("no verified user identity — long-term memory refused")
    return email


def topic_path(topic: str, content: str) -> str:
    """``/<topic>/<slug>``: the same topic overwrites (one current value), otherwise a content hash keeps notes apart."""
    t = re.sub(r"[^0-9A-Za-z가-힣_-]+", "-", (topic or "").strip()).strip("-")[:60] or "note"
    if topic and topic.strip():
        return f"/facts/{t}"
    return f"/notes/{hashlib.sha1(content.encode()).hexdigest()[:16]}"


def ts_text(v) -> str | None:
    """protobuf Timestamp (SDK) → ISO text."""
    if v is None:
        return None
    f = getattr(v, "ToJsonString", None)
    return f() if callable(f) else str(v)


def check_content(content: str) -> str | None:
    c = (content or "").strip()
    if not c:
        return "빈 내용은 기억할 수 없습니다"
    if len(c) > MAX_CONTENT:
        return f"{MAX_CONTENT}자 이하로 줄여 주세요"
    if any(p.search(c) for p in SECRET_RE):
        return "비밀번호 · 키 같은 값은 기억하지 않습니다"
    return None


class MemoryClient:
    """One (store, actor) partition. ``api`` = ``WorkspaceClient().agent_kit`` of the runtime app identity."""

    def __init__(self, api, cfg: MemoryConfig, actor: str) -> None:
        self.api, self.cfg, self.actor = api, cfg, actor

    def remember(self, content: str, topic: str = "") -> dict[str, Any]:
        from databricks.sdk.service.agentkit import ManagedMemoryEntry, ManagedMemoryEntrySourceType

        err = check_content(content)
        if err:
            return {"ok": False, "message": err}
        path = topic_path(topic, content)
        entry = ManagedMemoryEntry(actor_id=self.actor, path=path, content=content.strip(),
                                   description=(topic or content)[:200],
                                   source_type=ManagedMemoryEntrySourceType.MANAGED_MEMORY_ENTRY_SOURCE_TYPE_AGENT)
        try:
            e = self.api.create_memory(self.cfg.store, entry)
            return {"ok": True, "path": path, "name": e.name, "action": "created"}
        except Exception as ex:  # noqa: BLE001
            if "already" not in str(ex).lower() and "exists" not in str(ex).lower():
                raise
        from databricks.sdk.common.types.fieldmask import FieldMask

        cur = next((m for m in self.api.list_memories(self.cfg.store, self.actor, page_size=100) if m.path == path),
                   None)
        if cur is None:
            return {"ok": False, "message": "같은 항목을 찾지 못했습니다"}
        self.api.update_memory(cur.name, ManagedMemoryEntry(actor_id=self.actor, path=path, content=content.strip(),
                                                            description=(topic or content)[:200]),
                               FieldMask(field_mask=["content", "description"]))
        return {"ok": True, "path": path, "name": cur.name, "action": "updated"}

    def recall(self, query: str, limit: int | None = None) -> list[dict[str, Any]]:
        out = []
        for r in self.api.search_memories(self.cfg.store, self.actor, query or "*",
                                          page_size=max(1, min(int(limit or self.cfg.recall_limit), 20))):
            e = r.managed_memory_entry
            if e is None or e.actor_id != self.actor:  # defensive: never surface another actor's entry
                continue
            out.append({"path": e.path, "content": e.content or "", "score": round(float(r.score or 0), 4),
                        "updated": ts_text(e.update_time)})
        return out

    def list_all(self) -> list[dict[str, Any]]:
        return [{"path": m.path, "content": m.content or "", "name": m.name}
                for m in self.api.list_memories(self.cfg.store, self.actor, page_size=100) if m.actor_id == self.actor]


def recall_context(client: MemoryClient, question: str) -> str:
    """Top matches as a system-prompt block (empty when nothing relevant)."""
    try:
        hits = client.recall(question)
    except Exception as e:  # noqa: BLE001 — memory is an aid, the turn must go on
        log.warning("memory recall failed: %s", type(e).__name__)
        return ""
    if not hits:
        return ""
    lines = ["", "## 이 사용자에 대해 기억하는 것 (필요할 때만 쓰고, 틀리면 바로잡기)"]
    lines += [f"- {h['content'][:300]}" for h in hits]
    return "\n".join(lines)


def make_client(plan_memory: dict | None, app_client, user_email: str, project_key: str = "") -> MemoryClient | None:
    cfg = MemoryConfig.from_plan(plan_memory, project_key)
    if not cfg.enabled:
        return None
    return MemoryClient(app_client.agent_kit, cfg, actor_for(cfg, user_email))


def langchain_tools(plan_memory: dict | None, app_client, user_email: str, project_key: str = "") -> list:
    """``remember`` · ``recall`` tools for the plan's long-term memory (none when ``long_term = off``)."""
    import asyncio

    import mlflow
    from langchain_core.tools import StructuredTool
    from mlflow.entities import SpanType

    client = make_client(plan_memory, app_client, user_email, project_key)
    if client is None:
        return []
    scope = "팀이 함께 쓰는" if client.cfg.long_term == "per_team" else "이 사용자의"

    async def _remember(content: str, topic: str = "") -> str:
        with mlflow.start_span(name="memory.remember", span_type=SpanType.TOOL) as sp:
            sp.set_inputs({"topic": topic, "chars": len(content or "")})
            r = await asyncio.to_thread(client.remember, content, topic)
            sp.set_outputs({k: v for k, v in r.items() if k != "name"})
            return "기억했습니다" if r.get("ok") else f"기억하지 않았습니다: {r.get('message')}"

    async def _recall(query: str) -> str:
        with mlflow.start_span(name="memory.recall", span_type=SpanType.RETRIEVER) as sp:
            sp.set_inputs({"query": query})
            hits = await asyncio.to_thread(client.recall, query)
            sp.set_outputs({"hits": len(hits)})
            return "\n".join(f"- {h['content']}" for h in hits) or "기억한 내용이 없습니다"

    return [
        StructuredTool.from_function(
            coroutine=_remember, name="remember",
            description=f"{scope} 선호 · 사실 · 결정을 장기 기억에 저장한다. 사용자가 기억해 달라고 하거나 다음에도 쓸 정보일 때만. "
                        "topic 을 주면 같은 주제의 예전 값을 바꾼다 (예: topic='출장 숙소 선호'). 비밀번호 · 키는 저장하지 않는다."),
        StructuredTool.from_function(
            coroutine=_recall, name="recall",
            description=f"{scope} 장기 기억에서 질문과 관련된 내용을 찾는다."),
    ]


def summarize_entries(entries: Iterable[Any]) -> list[dict]:
    return [{"path": getattr(e, "path", None), "content": (getattr(e, "content", "") or "")[:200]} for e in entries]
