"""/api/memory — memory menu: stores · store rules · agent memory settings · "my memory" · deletion · retention.

Memory itself is Databricks Agent Memory · Sessions (managed, Lakebase-backed) — the shell only lists it,
keeps the rules (which store serves a project or a data class, retention days) and submits the
``memory_purge`` job. ``actor_id`` is not an access boundary (anyone with store access reads every actor), so
isolation is by store: one store per project or per data class (workspace limit 50 stores).
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import zlib
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import Column, DateTime, Integer, MetaData, Table, Text, and_, desc, select, update
from sqlalchemy.dialects.postgresql import JSONB, UUID, insert as pg_insert

from backend import reconcile, repo
from backend.deps import Ctx, ctx, project_roles, require_admin
from backend.errors import Problem, forbidden
from backend.state import get_state
from platform_core import audit
from platform_core.util import uuid7

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/memory", tags=["memory"])

_md = MetaData()
T_RULES = Table(
    "memory_rules", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("scope_type", Text), Column("scope_key", Text),
    Column("memory_store", Text), Column("session_store", Text), Column("retention_days", Integer),
    Column("actor_mode", Text), Column("updated_by", Text), Column("updated_at", DateTime(timezone=True)),
    schema="data")
T_DEL = Table(
    "memory_deletions", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("actor_email", Text), Column("mode", Text),
    Column("scope", JSONB), Column("job_run_id", UUID(as_uuid=True)), Column("status", Text),
    Column("result", JSONB), Column("requested_by", Text), Column("created_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)), schema="data")

STORE_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,54}[a-z0-9]$")
STORE_LIMIT = 50
DATA_CLASSES = ("public", "internal", "confidential", "restricted")
RUNTIME_SESSION_STORE = os.environ.get("AS_RUNTIME_SESSION_STORE", "session-stores/agent-studio-rt-sessions")


def _ts(v) -> str | None:
    """SDK timestamps are protobuf Timestamps → ISO text."""
    if v is None or isinstance(v, str):
        return v
    f = getattr(v, "ToJsonString", None)
    return f() if callable(f) else str(v)


class Memory:
    """Agent Memory · Sessions API (``w.agent_kit``). User token first, app SP for listing."""

    def _user(self, token: str | None):
        from databricks.sdk import WorkspaceClient

        from backend.modules.data_connect import _host

        if not token:
            raise PermissionError("no user token")
        return WorkspaceClient(host=_host(), token=token, auth_type="pat")

    def _sp(self):
        from databricks.sdk import WorkspaceClient

        return WorkspaceClient()

    def _call(self, token, fn):
        from backend.modules.data_connect import _scope_or_auth

        try:
            return fn(self._user(token).agent_kit)
        except Exception as e:  # noqa: BLE001
            if isinstance(e, PermissionError) or _scope_or_auth(e):
                return fn(self._sp().agent_kit)
            raise

    def stores(self, token) -> dict:
        def go(api):
            mem = [{"name": s.name, "id": (s.name or "").split("/")[-1], "description": s.description,
                    "created": _ts(s.create_time), "backend": getattr(s.storage_backend, "backend_id", None)}
                   for s in api.list_memory_stores()]
            ses = [{"name": s.name, "id": (s.name or "").split("/")[-1], "description": s.description,
                    "created": _ts(s.create_time)} for s in api.list_session_stores()]
            return {"memory_stores": mem, "session_stores": ses}
        return self._call(token, go)

    def create_store(self, kind: str, store_id: str, description: str) -> dict:
        from databricks.sdk.service.agentkit import ManagedMemoryStore, SessionStore

        api = self._sp().agent_kit
        if kind == "memory":
            s = api.create_memory_store(ManagedMemoryStore(description=description), store_id)
        else:
            s = api.create_session_store(SessionStore(description=description), store_id)
        return {"name": s.name}

    def mine(self, token, actor: str, session_stores: list[str], memory_stores: list[str]) -> dict:
        flt = 'actor_id = "' + actor.replace('"', '\\"') + '"'

        def go(api):
            sessions, memories, errors = [], [], []
            for st in session_stores:
                try:
                    for s in api.list_sessions(st, filter=flt, page_size=50):
                        if s.actor_id == actor:
                            sessions.append({"store": st, "session_id": s.session_id, "name": s.name,
                                             "last_activity": _ts(s.last_activity_time),
                                             "created": _ts(s.create_time), "agent": (s.session_id or "").split(":")[0]})
                except Exception as e:  # noqa: BLE001
                    errors.append({"store": st, "error": str(e)[:200]})
            for st in memory_stores:
                try:
                    for m in api.list_memories(st, actor, page_size=100):
                        memories.append({"store": st, "path": m.path, "name": m.name, "content": (m.content or "")[:500],
                                         "description": m.description, "updated": _ts(m.update_time)})
                except Exception as e:  # noqa: BLE001
                    errors.append({"store": st, "error": str(e)[:200]})
            return {"sessions": sessions[:200], "memories": memories[:200], "errors": errors}
        return self._call(token, go)

    def run_now(self, job_id: int, params: dict[str, str], idem: str) -> int:
        return get_state().jobs.run_now(job_id, params, idem)

    def find_job(self, name: str) -> int | None:
        for j in self._sp().jobs.list(name=name):
            return int(j.job_id)
        return None


MEM = Memory()


def encode_payload(obj: Any) -> str:
    return base64.b64encode(zlib.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"), 9)).decode()


def store_names_for(project_key: str) -> dict[str, str]:
    """Naming rule: one store pair per project (trust boundary)."""
    base = f"agent-studio-{project_key}"[:44]
    return {"memory_store": f"memory-stores/{base}-memory", "session_store": f"session-stores/{base}-sessions"}


def resolve_rule(rules: list[dict], project: dict) -> dict:
    """Project rule wins; otherwise the data-class rule; otherwise the shared runtime default."""
    by = {(r["scope_type"], r["scope_key"]): r for r in rules}
    r = by.get(("project", project["key"])) or by.get(("data_class", project["data_class"]))
    if r:
        return r | {"source": r["scope_type"]}
    return {"memory_store": None, "session_store": RUNTIME_SESSION_STORE, "retention_days": 90,
            "actor_mode": "per_user", "source": "default"}


def agent_memory(spec: dict | None) -> dict:
    m = ((spec or {}).get("spec") or {}).get("memory") or {}
    return {"session": m.get("session", True), "long_term": m.get("long_term", "off"),
            "retention_days": m.get("retention_days", 90)}


LONG_TERM_NOTICE = "장기 기억은 관리자 설정이 필요합니다 — 실행 서버가 기억 저장소에 쓸 권한을 아직 받지 않았습니다"


def long_term_available() -> bool:
    """Long-term memory needs the runtime SP to hold WRITE on the memory stores (admin decision). Off until
    ``AS_LONG_TERM_MEMORY=on`` — session memory · my memories · deletion keep working."""
    return os.environ.get("AS_LONG_TERM_MEMORY", "off").lower() == "on"


@router.get("/availability", operation_id="memory_availability")
async def availability(x: Ctx = Depends(ctx)):
    on = long_term_available()
    return {"long_term": on, "notice": None if on else LONG_TERM_NOTICE}


async def memory_for_publish(conn, project: dict, spec_memory: dict | None) -> dict:
    """For publish (integration): Spec memory + the store from the rules → ``plan.memory`` for the harness."""
    m = agent_memory({"spec": {"memory": spec_memory or {}}})
    r = resolve_rule(await _rules(conn), project)
    return {"session": m["session"], "long_term": m["long_term"], "retention_days": m["retention_days"],
            "store": r.get("memory_store") if m["long_term"] != "off" and long_term_available() else None,
            "session_store": r.get("session_store"), "team_key": project["key"], "auto_recall": True}


async def _rules(conn) -> list[dict]:
    return repo.rows((await conn.execute(select(T_RULES).order_by(T_RULES.c.scope_type, T_RULES.c.scope_key))).all())


# ═══════════════════════════════════════════════════════════════════════════════
@router.get("/stores", operation_id="memory_stores")
async def stores(x: Ctx = Depends(ctx)):
    try:
        s = await asyncio.to_thread(MEM.stores, x.caller.user_token)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DATABRICKS_ERROR", "기억 저장소 목록을 읽지 못했습니다", str(e)[:300]) from e
    async with get_state().engine.connect() as conn:
        rules = await _rules(conn)
    used = len(s["memory_stores"]) + len(s["session_stores"])
    return s | {"rules": rules, "limit": STORE_LIMIT, "used": used,
                "runtime_session_store": RUNTIME_SESSION_STORE}


class RuleIn(BaseModel):
    scope_type: str  # project | data_class
    scope_key: str
    memory_store: str | None = None
    session_store: str | None = None
    retention_days: int = Field(default=90, ge=1, le=730)
    actor_mode: str = "per_user"
    create_stores: bool = False


@router.put("/rules", operation_id="memory_rule")
async def put_rule(body: RuleIn, x: Ctx = Depends(require_admin)):
    if body.scope_type not in ("project", "data_class"):
        raise Problem(400, "INVALID_SCOPE", "scope_type 은 project 또는 data_class")
    if body.scope_type == "data_class" and body.scope_key not in DATA_CLASSES:
        raise Problem(400, "INVALID_SCOPE", f"데이터 등급은 {', '.join(DATA_CLASSES)}")
    if body.actor_mode not in ("per_user", "per_team"):
        raise Problem(400, "INVALID_ACTOR_MODE", "actor_mode 는 per_user 또는 per_team")
    ms, ss = body.memory_store, body.session_store
    created = []
    if body.create_stores:
        key = body.scope_key if body.scope_type == "project" else f"class-{body.scope_key}"
        names = store_names_for(key)
        ms, ss = ms or names["memory_store"], ss or names["session_store"]
        for kind, full in (("memory", ms), ("session", ss)):
            sid = full.split("/")[-1]
            if not STORE_ID_RE.match(sid):
                raise Problem(400, "INVALID_STORE", "저장소 이름이 올바르지 않습니다", sid)
            try:
                await asyncio.to_thread(MEM.create_store, kind, sid, f"Agent Studio {body.scope_type}={body.scope_key}")
                created.append(full)
            except Exception as e:  # noqa: BLE001
                if "already" not in str(e).lower():
                    raise Problem(502, "STORE_CREATE_FAILED", "저장소를 만들지 못했습니다", str(e)[:300]) from e
    for s in (ms, ss):
        if s and not re.match(r"^(memory|session)-stores/[a-z][a-z0-9-]{1,55}$", s):
            raise Problem(400, "INVALID_STORE", "저장소 이름 형식: memory-stores/<id> · session-stores/<id>", s)
    async with get_state().engine.begin() as conn:
        stmt = pg_insert(T_RULES).values(id=uuid7(), scope_type=body.scope_type, scope_key=body.scope_key,
                                         memory_store=ms, session_store=ss, retention_days=body.retention_days,
                                         actor_mode=body.actor_mode, updated_by=x.email, updated_at=repo.now())
        await conn.execute(stmt.on_conflict_do_update(
            index_elements=["scope_type", "scope_key"],
            set_={"memory_store": ms, "session_store": ss, "retention_days": body.retention_days,
                  "actor_mode": body.actor_mode, "updated_by": x.email, "updated_at": repo.now()}))
        await audit.record(conn, actor=x.email, action="memory.rule.put", target_type="memory_rule",
                           target_id=f"{body.scope_type}:{body.scope_key}", detail={"created": created})
        rules = await _rules(conn)
    return {"rules": rules, "created": created}


@router.delete("/rules/{scope_type}/{scope_key}", operation_id="memory_rule_delete")
async def delete_rule(scope_type: str, scope_key: str, x: Ctx = Depends(require_admin)):
    async with get_state().engine.begin() as conn:
        await conn.execute(T_RULES.delete().where(and_(T_RULES.c.scope_type == scope_type,
                                                       T_RULES.c.scope_key == scope_key)))
        await audit.record(conn, actor=x.email, action="memory.rule.delete", target_type="memory_rule",
                           target_id=f"{scope_type}:{scope_key}")
    return {"ok": True}


@router.get("/agents", operation_id="memory_agents")
async def agents(project: str | None = None, x: Ctx = Depends(ctx)):
    """Per agent: memory setting from its Spec + the store that serves it (rule resolution)."""
    async with get_state().engine.connect() as conn:
        projects = {p["id"]: p for p in await repo.list_projects(conn)
                    if project_roles(x, p) and (not project or p["key"] == project)}
        rules = await _rules(conn)
        items = await repo.list_agents(conn, list(projects)) if projects else []
    out = []
    for a in items:
        p = projects[a["project_id"]]
        r = resolve_rule(rules, p)
        m = agent_memory(a.get("draft_spec"))
        warn = None if long_term_available() or m["long_term"] == "off" else LONG_TERM_NOTICE
        if m["long_term"] != "off" and p["data_class"] not in ("public", "internal"):
            warn = "이 등급의 장기 기억은 전용 실행 서버에서만 됩니다"
        out.append({"agent_id": a["id"], "name": a["name"], "display_name": a["display_name"],
                    "project_key": p["key"], "data_class": p["data_class"], "memory": m,
                    "session_store": r.get("session_store"), "memory_store": r.get("memory_store"),
                    "rule_source": r["source"], "warning": warn,
                    "can_edit": bool(project_roles(x, p) & {"owners", "developers", "admin"})})
    return {"items": out, "long_term_available": long_term_available(),
            "long_term_notice": None if long_term_available() else LONG_TERM_NOTICE}


class AgentMemoryIn(BaseModel):
    long_term: str  # off | per_user | per_team
    session: bool | None = None
    retention_days: int | None = Field(default=None, ge=1, le=730)


def apply_memory_setting(draft: dict | None, body: "AgentMemoryIn") -> dict:
    """Agent Spec ``spec.memory`` 만 바꾼 새 초안 (다른 절은 그대로)."""
    d = json.loads(json.dumps(draft or {}))
    spec = d.setdefault("spec", {})
    m = dict(spec.get("memory") or {})
    m["long_term"] = body.long_term
    if body.session is not None:
        m["session"] = body.session
    if body.retention_days is not None:
        m["retention_days"] = body.retention_days
    spec["memory"] = m
    return d


@router.put("/agents/{agent_id}", operation_id="memory_agent_set")
async def set_agent_memory(agent_id: str, body: AgentMemoryIn, x: Ctx = Depends(ctx)):
    """에이전트별 장기 기억 켜기 · 끄기 (초안 Spec 의 memory 절). 배포 환경에서는 켜기를 막음 — 실행 서버가
    기억 저장소에 쓸 권한을 받기 전까지 (AS_LONG_TERM_MEMORY=on 일 때만). 끄기 · 대화 이어 가기는 언제나 됨."""
    if body.long_term not in ("off", "per_user", "per_team"):
        raise Problem(400, "INVALID_MEMORY", "long_term 은 off · per_user · per_team")
    if body.long_term != "off" and not long_term_available():
        raise Problem(409, "LONG_TERM_OFF", LONG_TERM_NOTICE)
    async with get_state().engine.begin() as conn:
        try:
            a = await repo.get_agent(conn, agent_id)
        except Exception as e:  # noqa: BLE001 — malformed id
            raise Problem(404, "NOT_FOUND", "에이전트를 찾을 수 없습니다") from e
        if not a:
            raise Problem(404, "NOT_FOUND", "에이전트를 찾을 수 없습니다")
        p = await repo.get_project_by_id(conn, a["project_id"])
        if not project_roles(x, p) & {"owners", "developers", "admin"}:
            raise forbidden(f"과제 {p['key']} 의 빌더 권한이 필요합니다")
        if body.long_term != "off" and p["data_class"] not in ("public", "internal"):
            raise Problem(409, "LONG_TERM_CLASS", "이 등급의 장기 기억은 전용 실행 서버에서만 됩니다")
        draft = apply_memory_setting(a.get("draft_spec"), body)
        await repo.save_draft(conn, a["id"], draft)
        await audit.record(conn, actor=x.email, action="memory.agent.set", target_type="agent",
                           target_id=str(a["id"]), project_id=p["id"], detail={"memory": draft["spec"]["memory"]})
    return {"agent_id": str(a["id"]), "memory": agent_memory(draft), "long_term_available": long_term_available()}


async def _my_stores(x: Ctx) -> tuple[list[str], list[str]]:
    async with get_state().engine.connect() as conn:
        rules = await _rules(conn)
        projects = [p for p in await repo.list_projects(conn) if project_roles(x, p)]
    ss = {RUNTIME_SESSION_STORE} | {r["session_store"] for r in rules if r.get("session_store")}
    ms = {r["memory_store"] for r in rules if r.get("memory_store")}
    for p in projects:
        r = resolve_rule(rules, p)
        if r.get("session_store"):
            ss.add(r["session_store"])
        if r.get("memory_store"):
            ms.add(r["memory_store"])
    return sorted(ss), sorted(ms)


@router.get("/mine", operation_id="memory_mine")
async def mine(x: Ctx = Depends(ctx)):
    """"내 기억" — my conversations (sessions) and long-term memory entries, actor = my verified email."""
    ss, ms = await _my_stores(x)
    await _refresh_deletions(x.email)
    try:
        got = await asyncio.to_thread(MEM.mine, x.caller.user_token, x.email, ss, ms)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DATABRICKS_ERROR", "기억을 읽지 못했습니다", str(e)[:300]) from e
    async with get_state().engine.begin() as conn:
        await _apply_deletions(conn, x.email)
        dels = repo.rows((await conn.execute(select(T_DEL).where(T_DEL.c.actor_email == x.email).order_by(
            desc(T_DEL.c.created_at)).limit(10))).all())
    return got | {"session_stores": ss, "memory_stores": ms, "deletions": dels}


async def _refresh_deletions(email: str | None) -> None:
    st = get_state()
    async with st.engine.connect() as conn:
        qy = select(T_DEL).where(T_DEL.c.status.in_(("queued", "running")))
        if email:
            qy = qy.where(T_DEL.c.actor_email == email)
        pend = repo.rows((await conn.execute(qy)).all())
    for d in pend:
        if not d.get("job_run_id"):
            continue
        async with st.engine.connect() as conn:
            jr = await repo.get_job_run(conn, d["job_run_id"])
        if jr and jr["state"] in ("queued", "running"):
            try:
                await reconcile.reconcile_one(st, jr)
            except Exception:  # noqa: BLE001
                log.exception("reconcile failed for %s", d["job_run_id"])


async def _apply_deletions(conn, email: str | None) -> None:
    qy = select(T_DEL).where(T_DEL.c.status.in_(("queued", "running")))
    if email:
        qy = qy.where(T_DEL.c.actor_email == email)
    for d in repo.rows((await conn.execute(qy)).all()):
        jr = await repo.get_job_run(conn, d["job_run_id"]) if d.get("job_run_id") else None
        if not jr:
            continue
        if jr["state"] in ("succeeded", "failed"):
            res = jr.get("result") or {}
            ok = jr["state"] == "succeeded" and bool(res.get("ok"))
            await conn.execute(update(T_DEL).where(T_DEL.c.id == d["id"]).values(
                status="succeeded" if ok else "failed", finished_at=repo.now(),
                result=res or {"error": (jr.get("error") or "")[:1000]}))
        elif jr["state"] == "running" and d["status"] == "queued":
            await conn.execute(update(T_DEL).where(T_DEL.c.id == d["id"]).values(status="running"))


_JOB: dict[str, int] = {}


async def _purge_job_id() -> int:
    if os.environ.get("AS_MEMORY_PURGE_JOB_ID"):
        return int(os.environ["AS_MEMORY_PURGE_JOB_ID"])
    if "id" not in _JOB:
        try:
            jid = await asyncio.to_thread(MEM.find_job, "agent-studio-memory-purge")
        except Exception:  # noqa: BLE001
            jid = None
        if not jid:
            raise Problem(503, "JOB_NOT_CONFIGURED", "작업이 아직 연결되지 않았습니다",
                          "AS_MEMORY_PURGE_JOB_ID / job 'agent-studio-memory-purge'")
        _JOB["id"] = jid
    return _JOB["id"]


async def _submit_purge(x: Ctx, *, actor: str | None, mode: str, cfg: dict, key: str) -> dict:
    st = get_state()
    job_id = await _purge_job_id()
    async with st.engine.begin() as conn:
        existing = await repo.job_run_by_key(conn, key)
        if existing:
            d = repo.row((await conn.execute(select(T_DEL).where(T_DEL.c.job_run_id == existing["id"]))).first())
            return {"deletion": d, "job_run": existing["id"]}
        did = uuid7()
        jr = await repo.create_job_run(conn, job_kind="memory_purge", job_id=job_id, subject_type="memory_deletion",
                                       subject_id=did, idempotency_key=key, submitted_by=x.email)
        await conn.execute(T_DEL.insert().values(id=did, actor_email=actor, mode=mode,
                                                 scope={k: v for k, v in cfg.items() if k != "mode"},
                                                 job_run_id=jr["id"], status="queued", requested_by=x.email,
                                                 created_at=repo.now()))
        await audit.record(conn, actor=x.email, action=f"memory.purge.{mode}", target_type="memory_deletion",
                           target_id=str(did), detail={"actor": actor, "dry_run": cfg.get("dry_run", False)})
    try:
        run_id = await asyncio.to_thread(MEM.run_now, job_id, {"config_b64": encode_payload(cfg),
                                                               "deletion_id": str(did)}, jr["id"].replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr["id"], state="failed", error=f"submit failed: {e}"[:2000])
            await conn.execute(update(T_DEL).where(T_DEL.c.id == did).values(status="failed"))
        raise Problem(502, "JOB_SUBMIT_FAILED", "삭제 작업을 시작하지 못했습니다", str(e)[:300]) from e
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
        d = repo.row((await conn.execute(select(T_DEL).where(T_DEL.c.id == did))).first())
    return {"deletion": d, "job_run": jr["id"], "run_id": run_id}


class DeleteMineIn(BaseModel):
    session_ids: list[str] = []  # empty = everything (sessions + memories)
    confirm: bool = False


@router.post("/mine/delete", status_code=202, operation_id="memory_delete_mine")
async def delete_mine(body: DeleteMineIn, x: Ctx = Depends(ctx)):
    """Actor = the caller's verified email (never a request field). Sessions AND memories are deleted."""
    if not body.confirm:
        raise Problem(400, "CONFIRM_REQUIRED", "삭제를 확인해 주세요")
    ss, ms = await _my_stores(x)
    cfg = {"mode": "user", "actor": x.email, "session_stores": ss, "memory_stores": ms,
           "session_ids": body.session_ids[:200]}
    key = f"purge:{x.email}:{uuid7()}"
    return await _submit_purge(x, actor=x.email, mode="user", cfg=cfg, key=key)


class RetentionIn(BaseModel):
    dry_run: bool = True


@router.post("/retention/run", status_code=202, operation_id="memory_retention")
async def retention(body: RetentionIn, x: Ctx = Depends(require_admin)):
    async with get_state().engine.connect() as conn:
        rules = await _rules(conn)
    ret = [{"session_store": r.get("session_store"), "memory_store": r.get("memory_store"),
            "days": r["retention_days"]} for r in rules if r.get("session_store") or r.get("memory_store")]
    if not any(r.get("session_store") == RUNTIME_SESSION_STORE for r in ret):
        ret.append({"session_store": RUNTIME_SESSION_STORE, "memory_store": None, "days": 90})
    cfg = {"mode": "retention", "retention": ret, "dry_run": body.dry_run}
    return await _submit_purge(x, actor=None, mode="retention", cfg=cfg, key=f"retention:{uuid7()}")


@router.get("/deletions", operation_id="memory_deletions")
async def deletions(x: Ctx = Depends(ctx)):
    await _refresh_deletions(None if x.is_admin else x.email)
    async with get_state().engine.begin() as conn:
        await _apply_deletions(conn, None if x.is_admin else x.email)
        qy = select(T_DEL).order_by(desc(T_DEL.c.created_at)).limit(50)
        if not x.is_admin:
            qy = qy.where(T_DEL.c.actor_email == x.email)
        items = repo.rows((await conn.execute(qy)).all())
    return {"items": items}


@router.get("/deletions/{did}", operation_id="memory_deletion")
async def deletion(did: str, x: Ctx = Depends(ctx)):
    await _refresh_deletions(None if x.is_admin else x.email)
    async with get_state().engine.begin() as conn:
        await _apply_deletions(conn, None if x.is_admin else x.email)
        d = repo.row((await conn.execute(select(T_DEL).where(T_DEL.c.id == did))).first())
    if d is None or (not x.is_admin and d["actor_email"] != x.email):
        raise forbidden("본인 삭제 요청만 볼 수 있습니다")
    return d
