"""/api/a2a — 내 에이전트 공개(A2A 서버 · MCP 서버) · 외부 A2A 에이전트(등록 · 호출) · 통합 레지스트리.

Native first (설계 결정 최상위 원칙):
- 외부 A2A 등록 · 권한 원본 = **UC agent services** ``AGENT_SERVICE_TYPE_EXTERNAL`` + **UC HTTP 연결**(Beta, 관리자 승인
  ``core.beta_features.agent_services``). 주소 · 인증 정보는 UC 연결에만, 누가 쓰나는 UC ``EXECUTE``. 카드는 저장하지 않고
  매번 읽어 10분 메모리 캐시만 둔다. 예전 앱 표 ``hub.external_agents`` 는 읽기 전용(이전 등록분)으로만 합쳐 보여 준다.
- 내 에이전트 공개 등록 = 같은 agent services(EXTERNAL) — 셸 게이트웨이 주소를 가리키는 UC 연결 + agent service 로
  Catalog Explorer 에 보이게 한다(앱 표 없음).
- 레지스트리 = 허브 게시 에이전트 + UC agent services + UC MCP services + 스킬 라이브러리를 **합쳐 보여 주기만**(사본 없음).
- A2A 호출 자체: Databricks native 호출 프로토콜 없음(agent services 는 Beta 동안 호출 불가) → 프로토콜 계층만 최소 구현
  (``harness.a2a``). 실행은 허브 대화와 같은 런타임 경로(공용 런타임 · 에이전트 전용 앱 · 코드 앱), 대화 기록은 허브와
  같은 ``hub.chat_turns`` 한 줄(작업 id = turn id, contextId = session_id).

A2A 1.0 서버 (에이전트마다):
  GET  /api/a2a/agents/{id}/.well-known/agent-card.json   Agent Card (``?version=0.3`` → 0.3 모양)
  POST /api/a2a/agents/{id}                               JSON-RPC: SendMessage · SendStreamingMessage · GetTask ·
                                                          ListTasks · CancelTask (0.3 이름 message/send … 도 받음)
  POST /api/a2a/agents/{id}/message:send | message:stream, GET /tasks/{tid}, POST /tasks/{tid}:cancel  (HTTP+JSON)
MCP 서버 (Streamable HTTP, JSON 응답):
  POST /api/a2a/agents/{id}/mcp   도구 1개 ``ask_<이름>``   ·   POST /api/a2a/mcp  쓸 수 있는 게시 에이전트 전부
인증: Databricks Apps 앞단이 Databricks OAuth(사용자 U2M · 서비스 주체 M2M) 토큰을 검증 → 셸 CAN_USE.
권한: 배치 ``allowed_groups``(과제 그룹) — 허브 대화와 같은 판정(``hub._agent_and_version``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from collections import OrderedDict
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.state import get_state
from harness import a2a as A
from platform_core import audit

log = logging.getLogger("a2a")
router = APIRouter(prefix="/api/a2a", tags=["a2a"])

MCP_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25")
CARD_TTL_S = 600
TASK_CACHE_MAX = 500
MARK = "[agent-studio a2a]"  # UC comment marker: "<설명> [agent-studio a2a] card=<url> auth=<mode> agent=<id>"


# ═══════════════════════════════════════════════════════════════════════════════
# small pure helpers
# ═══════════════════════════════════════════════════════════════════════════════
def slug(s: str, n: int = 40) -> str:
    v = re.sub(r"[^a-z0-9_]+", "_", (s or "").lower()).strip("_")
    if not v or not v[0].isalpha():
        v = f"a_{v}".strip("_")
    return v[:n]


def public_base(request: Request) -> str:
    """Shell's own external address (Apps ingress forwards the original host)."""
    env = os.environ.get("AS_SHELL_URL") or os.environ.get("DATABRICKS_APP_URL")
    if env:
        return env.rstrip("/")
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    proto = request.headers.get("x-forwarded-proto") or ("http" if host.startswith(("localhost", "127.")) else "https")
    return f"{proto}://{host}".rstrip("/")


def endpoints(base: str, agent_id: str) -> dict[str, str]:
    root = f"{base}/api/a2a/agents/{agent_id}"
    return {"card": f"{root}/.well-known/agent-card.json", "jsonrpc": root, "rest": root, "mcp": f"{root}/mcp"}


def mark_comment(description: str, **kv: str) -> str:
    extra = " ".join(f"{k}={v}" for k, v in kv.items() if v)
    return f"{(description or '').strip()[:800]} {MARK} {extra}".strip()


def parse_mark(comment: str | None) -> dict[str, str]:
    c = comment or ""
    if MARK not in c:
        return {"description": c.strip()}
    desc, _, rest = c.partition(MARK)
    out = {"description": desc.strip()}
    for tok in rest.split():
        k, _, v = tok.partition("=")
        if v:
            out[k] = v
    return out


def decisions_from(text: str, data: Any) -> dict | None:
    """A2A follow-up on an input-required task → harness resume payload."""
    if isinstance(data, dict) and isinstance(data.get("decisions"), list):
        return {"decisions": data["decisions"]}
    if isinstance(data, dict) and data.get("type") in ("approve", "reject"):
        return {"decisions": [data]}
    t = (text or "").strip().lower()
    if t in ("approve", "approved", "yes", "y", "ok", "승인", "예", "네"):
        return {"decisions": [{"type": "approve"}]}
    if t.startswith(("reject", "no", "거절", "아니")):
        return {"decisions": [{"type": "reject", "message": text.strip() or "사용자가 거절함"}]}
    return None


def expand_decisions(resume: dict, interrupt: dict | None) -> dict:
    """One decision per pending action request (the runtime expects as many as it asked)."""
    reqs = ((interrupt or {}).get("value") or {}).get("action_requests") or [1]
    ds = resume.get("decisions") or []
    if len(ds) == 1 and len(reqs) > 1:
        return {"decisions": ds * len(reqs)}
    return resume


def tool_name_for(agent: dict) -> str:
    return ("ask_" + slug(agent.get("name") or "agent", 58))[:64]


# ═══════════════════════════════════════════════════════════════════════════════
# task cache (memory only — durable record is hub.chat_turns)
# ═══════════════════════════════════════════════════════════════════════════════
class TaskCache:
    def __init__(self, max_items: int = TASK_CACHE_MAX, ttl_s: int = 3600) -> None:
        self._d: OrderedDict[str, tuple[float, dict]] = OrderedDict()
        self.max, self.ttl = max_items, ttl_s

    def put(self, tid: str, v: dict) -> dict:
        self._d[tid] = (time.monotonic(), v)
        self._d.move_to_end(tid)
        while len(self._d) > self.max:
            self._d.popitem(last=False)
        return v

    def get(self, tid: str) -> dict | None:
        hit = self._d.get(tid)
        if not hit or time.monotonic() - hit[0] > self.ttl:
            return None
        return hit[1]


TASKS = TaskCache()
_CARDS: dict[str, tuple[float, dict]] = {}


def task_state_of(status: str) -> str:
    return {"completed": "TASK_STATE_COMPLETED", "interrupted": "TASK_STATE_INPUT_REQUIRED",
            "failed": "TASK_STATE_FAILED", "running": "TASK_STATE_WORKING", "decided": "TASK_STATE_COMPLETED",
            "canceled": "TASK_STATE_CANCELED"}.get(status or "", A.norm_state(status))


# ═══════════════════════════════════════════════════════════════════════════════
# running one turn of a published agent (same path as the hub chat)
# ═══════════════════════════════════════════════════════════════════════════════
def runtime_client_for(st, v: dict, pl: dict):
    """Shared runtime · per-agent app · imported code app — the same choice as the hub chat (hub.runtime_client_for)."""
    from backend.modules.hub import runtime_client_for as pick

    return pick(st, v, pl)


async def resolve_agent(x: Ctx, agent_id: str) -> tuple[dict, dict, dict]:
    from backend.modules.hub import _agent_and_version

    try:
        uuid.UUID(agent_id)
    except ValueError as e:
        raise not_found("에이전트") from e
    return await _agent_and_version(agent_id, x)


async def run_turn(x: Ctx, agent_id: str, text: str, *, session_id: str | None = None, resume: dict | None = None,
                   channel: str = "a2a", ava: tuple | None = None) -> AsyncIterator[tuple[str, dict]]:
    """Yields ("start"|"delta"|"interrupt"|"trace"|"error"|"done", payload). Records hub.chat_turns + audit."""
    from backend.runtime_client import RuntimeError_, text_of_delta

    st = get_state()
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행이 꺼져 있어 에이전트를 부를 수 없습니다")
    a, v, pl = ava or await resolve_agent(x, agent_id)
    client = runtime_client_for(st, v, pl)
    session_id = session_id or f"a2a-{uuid.uuid4()}"
    agent_ref = f"{agent_id}@{v['semver']}"
    preview = text if resume is None else f"[resume] {json.dumps(resume, ensure_ascii=False)[:200]}"
    async with st.engine.begin() as conn:
        turn = await repo.create_turn(conn, agent_id=agent_id, agent_version_id=v["id"], session_id=session_id,
                                      user_email=x.email, question_preview=preview[:500], status="running")
    tid = str(turn["id"])
    t0 = time.monotonic()
    answer: list[str] = []
    trace_id, status, err, pending, last_mid = None, "completed", None, None, None
    yield "start", {"task_id": tid, "context_id": session_id, "agent": a, "version": v}
    try:
        kw: dict[str, Any] = {"agent_ref": agent_ref, "message": text, "session_id": session_id,
                              "user_token": x.caller.user_token, "resume": resume}
        try:
            stream = client.stream(**kw, channel=channel)
        except TypeError:  # clients without a channel argument
            stream = client.stream(**kw)
        async for ev in stream:
            if ev.type == "delta":
                chunk = text_of_delta(ev.data.get("content"))
                if chunk:
                    mid = ev.data.get("id")
                    if answer and mid and last_mid and mid != last_mid:
                        chunk = "\n\n" + chunk
                    last_mid = mid or last_mid
                    answer.append(chunk)
                    yield "delta", {"text": chunk}
            elif ev.type == "interrupt":
                pending = {"id": ev.data.get("id"), "value": ev.data.get("value")}
                status = "interrupted"
                yield "interrupt", pending
            elif ev.type == "trace":
                trace_id = ev.data.get("trace_id") or trace_id
                status = ev.data.get("status") or status
                yield "trace", {"trace_id": trace_id}
            elif ev.type == "error" or ev.data.get("error"):
                e = ev.data.get("error") or ev.data
                err = {"code": str(e.get("code", "RUNTIME_ERROR")), "message": str(e.get("message", ""))[:500]}
    except RuntimeError_ as e:
        err = {"code": e.code, "message": str(e)[:500]}
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001
        err = {"code": "RUNTIME_ERROR", "message": f"{type(e).__name__}: {str(e)[:300]}"}
    if pending and status != "interrupted":
        status = "interrupted"
    final = "failed" if err else status
    full = "".join(answer)
    latency = int((time.monotonic() - t0) * 1000)
    async with st.engine.begin() as conn:
        await repo.update_turn(conn, turn["id"], trace_id=trace_id, status=final, answer_preview=full[:500],
                               latency_ms=latency, interrupt=pending)
        if resume is not None:
            from sqlalchemy import and_, update

            from platform_core.schema import chat_turns

            await conn.execute(update(chat_turns).where(and_(
                chat_turns.c.session_id == session_id, chat_turns.c.status == "interrupted",
                chat_turns.c.id != turn["id"])).values(status="decided", decided_at=repo.now()))
        await audit.record(conn, actor=x.email, action=f"{channel}.call", target_type="agent", target_id=agent_id,
                           detail={"turn_id": tid, "status": final, "trace_id": trace_id})
    TASKS.put(tid, {"agent_id": agent_id, "email": x.email, "context_id": session_id, "status": final, "text": full,
                    "interrupt": pending, "trace_id": trace_id, "error": err})
    if err:
        yield "error", err
    yield "done", {"task_id": tid, "context_id": session_id, "status": final, "text": full, "trace_id": trace_id,
                   "interrupt": pending, "latency_ms": latency, "error": err}


async def run_to_end(x: Ctx, agent_id: str, text: str, **kw) -> dict:
    done: dict = {}
    async for kind, d in run_turn(x, agent_id, text, **kw):
        if kind == "done":
            done = d
    return done


def task_from_done(d: dict, version: str = A.PROTOCOL_VERSION) -> dict:
    state = task_state_of(d["status"])
    status_text, status_data = None, None
    if d.get("interrupt"):
        status_text = "사람 승인이 필요합니다 — 같은 taskId 로 decisions(approve · reject)를 보내 이어 가세요"
        status_data = {"interrupt": d["interrupt"]}
    elif d.get("error"):
        status_text = (d["error"] or {}).get("message")
    return A.task_json(d["task_id"], d["context_id"], state, text=d.get("text") or "", status_text=status_text,
                       status_data=status_data, version=version,
                       metadata={"trace_id": d["trace_id"]} if d.get("trace_id") else None)


async def load_task(x: Ctx, agent_id: str, tid: str) -> dict:
    """Memory cache first, else the durable hub.chat_turns row (answer preview only). Owner = caller."""
    c = TASKS.get(tid)
    if c and c["agent_id"] == agent_id and c["email"].lower() == x.email.lower():
        return {"task_id": tid, "context_id": c["context_id"], "status": c["status"], "text": c["text"],
                "trace_id": c["trace_id"], "interrupt": c["interrupt"], "error": c.get("error")}
    try:
        uuid.UUID(tid)
    except ValueError as e:
        raise A.A2AError(A.TASK_NOT_FOUND, "작업을 찾을 수 없습니다") from e
    async with get_state().engine.connect() as conn:
        t = await repo.get_turn(conn, tid)
    if not t or str(t["agent_id"]) != agent_id or t["user_email"].lower() != x.email.lower():
        raise A.A2AError(A.TASK_NOT_FOUND, "작업을 찾을 수 없습니다")
    return {"task_id": tid, "context_id": t["session_id"], "status": t["status"], "text": t.get("answer_preview") or "",
            "trace_id": t.get("trace_id"), "interrupt": t.get("interrupt") if t["status"] == "interrupted" else None,
            "error": None}


# ═══════════════════════════════════════════════════════════════════════════════
# Agent Card
# ═══════════════════════════════════════════════════════════════════════════════
def card_for(st, a: dict, v: dict, base: str) -> dict:
    from backend.modules.hub_access import examples_of

    spec = ((v.get("spec") or {}).get("spec") or {})
    ep = endpoints(base, str(a["id"]))
    examples = examples_of(v.get("spec"), st.templates, a.get("template_id"))
    known = {s.get("ref"): s for s in st.skills_catalog or []}
    skills = [{"id": "ask", "name": a["display_name"], "description": a.get("description") or a["display_name"],
               "tags": ["chat", a.get("project_key") or ""], "examples": examples}]
    for s in spec.get("skills") or []:
        ref = s.get("ref") or ""
        meta = known.get(ref) or {}
        nm = ref.split(".")[-1] or "skill"
        skills.append({"id": f"skill-{nm}", "name": nm, "description": meta.get("description") or nm,
                       "tags": ["skill"]})
    from backend.modules import skills as sk

    try:
        host = sk._host()
    except Exception:  # noqa: BLE001
        host = ""
    return A.build_card(name=a["display_name"], description=a.get("description") or a["display_name"],
                        url=ep["jsonrpc"], rest_url=ep["rest"], version=v["semver"], skills=skills,
                        provider="Agent Studio", provider_url=base, host=host, streaming=True,
                        documentation_url=f"{base}/#/hub/{a['id']}/connect")


@router.get("/agents/{agent_id}/.well-known/agent-card.json", operation_id="a2a_agent_card")
@router.get("/agents/{agent_id}/agent-card.json", operation_id="a2a_agent_card_alias", include_in_schema=False)
async def agent_card(agent_id: str, request: Request, version: str | None = None, x: Ctx = Depends(ctx)):
    a, v, _ = await resolve_agent(x, agent_id)
    card = card_for(get_state(), a, v, public_base(request))
    return A.legacy_card(card) if (version or "").startswith("0.") else card


# ═══════════════════════════════════════════════════════════════════════════════
# A2A JSON-RPC
# ═══════════════════════════════════════════════════════════════════════════════
def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False, default=str)}\n\n"


async def _prepare_send(x: Ctx, agent_id: str, params: dict) -> dict:
    """Parse + decide new turn vs resume. Returns kwargs for run_turn."""
    m = A.parse_incoming(params)
    resume = None
    session = m["context_id"]
    if m["task_id"]:
        prev = await load_task(x, agent_id, m["task_id"])
        if prev["status"] != "interrupted":
            raise A.A2AError(A.UNSUPPORTED_OPERATION, "끝난 작업에는 이어 보낼 수 없습니다 — taskId 없이 contextId 로 보내세요")
        r = decisions_from(m["text"], m["data"])
        if r is None:
            raise A.A2AError(A.INVALID_PARAMS, "승인 대기 작업입니다 — data {decisions:[{type:approve|reject}]} 또는 "
                                               "text approve · reject 로 답하세요")
        resume = expand_decisions(r, prev.get("interrupt"))
        session = prev["context_id"]
    text = m["text"]
    if not text and m["data"] is not None and resume is None:
        text = json.dumps(m["data"], ensure_ascii=False)
    if not text and resume is None:
        raise A.A2AError(A.INVALID_PARAMS, "보낼 내용이 없습니다")
    return {"text": text, "session_id": session, "resume": resume}


async def _stream_sse(x: Ctx, agent_id: str, kw: dict, version: str, rid: Any, rest: bool,
                      ava: tuple) -> AsyncIterator[str]:
    def wrap(ev: dict) -> str:
        return _sse(ev if rest else A.rpc_ok(rid, ev))

    tid = ctxid = ""
    aid = ""
    first = True
    try:
        async for kind, d in run_turn(x, agent_id, kw["text"], session_id=kw["session_id"], resume=kw["resume"],
                                      ava=ava):
            if kind == "start":
                tid, ctxid, aid = d["task_id"], d["context_id"], f"answer-{d['task_id']}"
                yield wrap(A.stream_event("task", A.task_json(tid, ctxid, "TASK_STATE_SUBMITTED", version=version),
                                          version))
                yield wrap(A.status_update(tid, ctxid, "TASK_STATE_WORKING", version=version))
            elif kind == "delta":
                yield wrap(A.artifact_update(tid, ctxid, d["text"], artifact_id=aid, append=not first, last_chunk=False,
                                             version=version))
                first = False
            elif kind == "done":
                state = task_state_of(d["status"])
                if not first:
                    yield wrap(A.artifact_update(tid, ctxid, "", artifact_id=aid, append=True, last_chunk=True,
                                                 version=version))
                note, data = None, None
                if d.get("interrupt"):
                    note, data = "사람 승인이 필요합니다", {"interrupt": d["interrupt"]}
                elif d.get("error"):
                    note = d["error"].get("message")
                yield wrap(A.status_update(tid, ctxid, state, note, data=data, final=True, version=version))
    except Problem as e:
        yield _sse(A.rpc_err(rid, A.INTERNAL_ERROR, e.title, {"status": e.status, "code": e.code}))
    except A.A2AError as e:
        yield _sse(A.rpc_err(rid, e.code, e.message, e.data))


def _list_tasks_q(agent_id: str, email: str, context_id: str | None, limit: int):
    from sqlalchemy import and_, desc, select

    from platform_core.schema import chat_turns

    cond = [chat_turns.c.agent_id == uuid.UUID(agent_id), chat_turns.c.user_email == email]
    if context_id:
        cond.append(chat_turns.c.session_id == context_id)
    return select(chat_turns).where(and_(*cond)).order_by(desc(chat_turns.c.created_at)).limit(limit)


async def dispatch(x: Ctx, agent_id: str, verb: str, params: dict, version: str) -> Any:
    """Non-streaming verbs → result object (raises A2AError)."""
    if verb == "send":
        ava = await resolve_agent(x, agent_id)
        kw = await _prepare_send(x, agent_id, params)
        d = await run_to_end(x, agent_id, kw["text"], session_id=kw["session_id"], resume=kw["resume"], ava=ava)
        return A.send_result(task_from_done(d, version), version)
    if verb == "get":
        tid = str((params or {}).get("id") or "")
        return task_from_done(await load_task(x, agent_id, tid), version)
    if verb == "cancel":
        tid = str((params or {}).get("id") or "")
        t = await load_task(x, agent_id, tid)
        raise A.A2AError(A.TASK_NOT_CANCELABLE, "이 작업은 취소할 수 없습니다 (끝났거나 실행 중 취소 미지원)",
                         {"state": task_state_of(t["status"])})
    if verb == "list":
        p = params or {}
        limit = max(1, min(int(p.get("pageSize") or 20), 100))
        async with get_state().engine.connect() as conn:
            rows = repo.rows((await conn.execute(_list_tasks_q(agent_id, x.email, p.get("contextId"), limit))).all())
        tasks = [task_from_done({"task_id": str(r["id"]), "context_id": r["session_id"], "status": r["status"],
                                 "text": r.get("answer_preview") or "", "trace_id": r.get("trace_id"),
                                 "interrupt": r.get("interrupt") if r["status"] == "interrupted" else None},
                                version) for r in rows]
        return {"tasks": tasks, "nextPageToken": "", "pageSize": limit, "totalSize": len(tasks)}
    if verb == "card":
        raise A.A2AError(A.EXTENDED_CARD_NOT_CONFIGURED, "확장 카드는 제공하지 않습니다")
    if verb == "subscribe":
        raise A.A2AError(A.UNSUPPORTED_OPERATION, "작업 다시 구독은 지원하지 않습니다 — GetTask 로 확인하세요")
    raise A.A2AError(A.METHOD_NOT_FOUND, "지원하지 않는 메서드입니다")


@router.post("/agents/{agent_id}", operation_id="a2a_jsonrpc")
async def jsonrpc(agent_id: str, request: Request, x: Ctx = Depends(ctx),
                  a2a_version: str | None = Header(None, alias="A2A-Version")):
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(A.rpc_err(None, A.PARSE_ERROR, "JSON 을 읽지 못했습니다"))
    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
        return JSONResponse(A.rpc_err(body.get("id") if isinstance(body, dict) else None, A.INVALID_REQUEST,
                                      "JSON-RPC 2.0 요청이 아닙니다"))
    rid, method = body.get("id"), body["method"]
    version = A.version_of_request(method, a2a_version)
    verb = A.INCOMING.get(method)
    params = body.get("params") or {}
    try:
        if verb == "stream":
            ava = await resolve_agent(x, agent_id)
            kw = await _prepare_send(x, agent_id, params)
            return StreamingResponse(_stream_sse(x, agent_id, kw, version, rid, False, ava),
                                     media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        result = await dispatch(x, agent_id, verb or "", params, version)
        return JSONResponse(A.rpc_ok(rid, result))
    except A.A2AError as e:
        return JSONResponse(A.rpc_err(rid, e.code, e.message, e.data))
    except Problem as e:
        code = A.TASK_NOT_FOUND if e.status == 404 and e.code != "AGENT_NOT_PLACED" else A.INTERNAL_ERROR
        return JSONResponse(A.rpc_err(rid, code, e.title, {"status": e.status, "code": e.code, "detail": e.detail}))


# ── HTTP+JSON binding ─────────────────────────────────────────────────────────────────────
_HTTP_OF = {A.TASK_NOT_FOUND: 404, A.TASK_NOT_CANCELABLE: 400, A.INVALID_PARAMS: 400, A.UNSUPPORTED_OPERATION: 400,
            A.CONTENT_TYPE_NOT_SUPPORTED: 415, A.METHOD_NOT_FOUND: 404}


def _rest_err(e: A.A2AError) -> JSONResponse:
    return JSONResponse({"error": {"code": e.code, "message": e.message, "data": e.data}},
                        status_code=_HTTP_OF.get(e.code, 500))


@router.post("/agents/{agent_id}/message:send", operation_id="a2a_rest_send")
async def rest_send(agent_id: str, request: Request, x: Ctx = Depends(ctx)):
    try:
        return JSONResponse(await dispatch(x, agent_id, "send", await request.json(), A.PROTOCOL_VERSION))
    except A.A2AError as e:
        return _rest_err(e)


@router.post("/agents/{agent_id}/message:stream", operation_id="a2a_rest_stream")
async def rest_stream(agent_id: str, request: Request, x: Ctx = Depends(ctx)):
    try:
        ava = await resolve_agent(x, agent_id)
        kw = await _prepare_send(x, agent_id, await request.json())
    except A.A2AError as e:
        return _rest_err(e)
    return StreamingResponse(_stream_sse(x, agent_id, kw, A.PROTOCOL_VERSION, None, True, ava),
                             media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.post("/agents/{agent_id}/tasks/{tid}:cancel", operation_id="a2a_rest_cancel")
async def rest_cancel(agent_id: str, tid: str, x: Ctx = Depends(ctx)):
    try:
        return JSONResponse(await dispatch(x, agent_id, "cancel", {"id": tid}, A.PROTOCOL_VERSION))
    except A.A2AError as e:
        return _rest_err(e)


@router.get("/agents/{agent_id}/tasks/{tid}", operation_id="a2a_rest_get")
async def rest_get(agent_id: str, tid: str, x: Ctx = Depends(ctx)):
    try:
        return JSONResponse(await dispatch(x, agent_id, "get", {"id": tid}, A.PROTOCOL_VERSION))
    except A.A2AError as e:
        return _rest_err(e)


@router.get("/agents/{agent_id}/tasks", operation_id="a2a_rest_list")
async def rest_list(agent_id: str, contextId: str | None = None, pageSize: int = 20, x: Ctx = Depends(ctx)):  # noqa: N803
    await resolve_agent(x, agent_id)
    return JSONResponse(await dispatch(x, agent_id, "list", {"contextId": contextId, "pageSize": pageSize},
                                       A.PROTOCOL_VERSION))


# ═══════════════════════════════════════════════════════════════════════════════
# MCP server (Streamable HTTP, stateless, JSON responses)
# ═══════════════════════════════════════════════════════════════════════════════
def mcp_tool_def(a: dict) -> dict:
    return {"name": tool_name_for(a), "title": a.get("display_name") or a.get("name"),
            "description": (a.get("description") or a.get("display_name") or "") +
            " — Agent Studio 에이전트에게 묻고 답을 받습니다. 이어 묻기는 session_id, 승인 대기는 decisions 로 답합니다.",
            "inputSchema": {"type": "object", "properties": {
                "question": {"type": "string", "description": "에이전트에게 보낼 질문 · 요청"},
                "session_id": {"type": "string", "description": "이전 답의 session_id (이어 묻기)"},
                "decisions": {"type": "array", "description": "승인 대기 답: [{\"type\":\"approve\"}] 또는 reject",
                              "items": {"type": "object"}}}, "required": []},
            "annotations": {"readOnlyHint": False, "openWorldHint": True}}


async def mcp_call_agent(x: Ctx, agent_id: str, args: dict) -> dict:
    q = str(args.get("question") or "").strip()
    sid = args.get("session_id") or None
    resume = None
    if args.get("decisions"):
        if not sid:
            return {"content": [{"type": "text", "text": "decisions 에는 session_id 가 필요합니다"}], "isError": True}
        resume = {"decisions": list(args["decisions"])}
    if not q and resume is None:
        return {"content": [{"type": "text", "text": "question 이 비었습니다"}], "isError": True}
    d = await run_to_end(x, agent_id, q, session_id=sid, resume=resume)
    sc = {"session_id": d["context_id"], "task_id": d["task_id"], "state": task_state_of(d["status"]),
          "trace_id": d.get("trace_id")}
    if d.get("interrupt"):
        sc["interrupt"] = d["interrupt"]
        txt = (d.get("text") or "") + "\n\n[사람 승인이 필요합니다] 같은 session_id 와 decisions 로 다시 부르세요."
        return {"content": [{"type": "text", "text": txt.strip()}], "structuredContent": sc, "isError": False}
    if d.get("error"):
        return {"content": [{"type": "text", "text": f"실패: {d['error'].get('message')}"}], "structuredContent": sc,
                "isError": True}
    return {"content": [{"type": "text", "text": d.get("text") or ""}], "structuredContent": sc, "isError": False}


async def mcp_handle(msg: dict, tools: list[dict], call) -> dict | None:
    """One JSON-RPC message → response (None for notifications)."""
    rid, method = msg.get("id"), msg.get("method")
    if not isinstance(method, str):
        return A.rpc_err(rid, A.INVALID_REQUEST, "method 가 없습니다")
    if "id" not in msg or method.startswith("notifications/"):
        return None
    if method == "initialize":
        want = str((msg.get("params") or {}).get("protocolVersion") or "")
        return A.rpc_ok(rid, {"protocolVersion": want if want in MCP_VERSIONS else MCP_VERSIONS[-1],
                              "capabilities": {"tools": {"listChanged": False}},
                              "serverInfo": {"name": "agent-studio-agents", "title": "Agent Studio", "version": "1.0"},
                              "instructions": "Agent Studio 게시 에이전트를 도구로 부릅니다. 권한은 과제 그룹 기준입니다."})
    if method == "ping":
        return A.rpc_ok(rid, {})
    if method == "tools/list":
        return A.rpc_ok(rid, {"tools": tools})
    if method == "tools/call":
        p = msg.get("params") or {}
        name = p.get("name")
        if name not in {t["name"] for t in tools}:
            return A.rpc_err(rid, A.INVALID_PARAMS, f"알 수 없는 도구: {name}")
        try:
            return A.rpc_ok(rid, await call(name, p.get("arguments") or {}))
        except Problem as e:
            return A.rpc_ok(rid, {"content": [{"type": "text", "text": f"실패: {getattr(e, 'title', '') or e}"}],
                                  "isError": True})
    if method in ("resources/list", "prompts/list"):
        return A.rpc_ok(rid, {method.split("/")[0]: []})
    return A.rpc_err(rid, A.METHOD_NOT_FOUND, f"지원하지 않는 메서드: {method}")


async def _mcp_http(request: Request, tools: list[dict], call) -> Response:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return JSONResponse(A.rpc_err(None, A.PARSE_ERROR, "JSON 을 읽지 못했습니다"), status_code=400)
    msgs = body if isinstance(body, list) else [body]
    outs = [o for o in [await mcp_handle(m if isinstance(m, dict) else {}, tools, call) for m in msgs] if o is not None]
    if not outs:
        return Response(status_code=202)
    return JSONResponse(outs if isinstance(body, list) else outs[0])


@router.post("/agents/{agent_id}/mcp", operation_id="a2a_agent_mcp")
async def agent_mcp(agent_id: str, request: Request, x: Ctx = Depends(ctx)):
    a, _, _ = await resolve_agent(x, agent_id)
    tools = [mcp_tool_def(a)]

    async def call(_name: str, args: dict) -> dict:
        return await mcp_call_agent(x, agent_id, args)

    return await _mcp_http(request, tools, call)


@router.get("/agents/{agent_id}/mcp", include_in_schema=False)
@router.get("/mcp", include_in_schema=False)
async def mcp_get(agent_id: str | None = None):
    return Response(status_code=405, headers={"Allow": "POST"})


async def usable_agents(x: Ctx) -> list[dict]:
    from backend.modules.hub import _published, can_use

    return [a for a in await _published(x) if can_use(x, a.get("allowed_groups"))]


@router.post("/mcp", operation_id="a2a_hub_mcp")
async def hub_mcp(request: Request, x: Ctx = Depends(ctx)):
    """Every published agent the caller may use, one MCP tool each (name collisions get a short id suffix)."""
    agents = await usable_agents(x)
    tools, by_name = [], {}
    for a in agents:
        t = mcp_tool_def(a)
        if t["name"] in by_name:
            t["name"] = (t["name"][:55] + "_" + str(a["id"]).replace("-", "")[:8])
        by_name[t["name"]] = str(a["id"])
        tools.append(t)

    async def call(name: str, args: dict) -> dict:
        return await mcp_call_agent(x, by_name[name], args)

    return await _mcp_http(request, tools, call)


# ═══════════════════════════════════════════════════════════════════════════════
# Databricks calls (user identity) — UC connections · agent services · MCP services
# ═══════════════════════════════════════════════════════════════════════════════
def _do(token: str | None, method: str, path: str, *, query: dict | None = None, body: Any = None) -> Any:
    from backend.modules import skills as sk

    return sk.DBX.do(token, method, path, query=query, body=body)


async def _dbx(token: str | None, method: str, path: str, *, secrets: list[str | None] | None = None,
               code: str = "DATABRICKS_FAILED", title: str = "Databricks 호출에 실패했습니다", **kw) -> Any:
    try:
        return await asyncio.to_thread(_do, token, method, path, **kw)
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 필요합니다", str(e)) from e
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        for s in secrets or []:
            if s:
                msg = msg.replace(s, "***")
        low = msg.lower()
        st = 403 if any(k in low for k in ("permission", "forbidden", "not authorized", "does not have")) else \
            404 if "not found" in low or "does not exist" in low else 409 if "already exists" in low else 502
        raise Problem(st, code, title, msg[:400]) from e


async def beta_on() -> bool:
    try:
        from backend.modules.policy import beta_flags

        return bool((await beta_flags()).get("agent_services"))
    except Exception:  # noqa: BLE001
        return False


def svc_full(name: str) -> str:
    """``agent-services/c.s.id`` or ``c.s.id`` → ``c.s.id``."""
    return name.removeprefix("agent-services/")


async def list_agent_services(token: str | None) -> list[dict]:
    """UC agent services visible to the caller (UC shows only what they hold a privilege on — EXECUTE etc.)."""
    out: list[dict] = []
    page = None
    for _ in range(10):
        q = {"page_size": 100} | ({"page_token": page} if page else {})
        r = await _dbx(token, "GET", "/api/2.1/unity-catalog/agent-services", query=q, code="AGENT_SERVICES_FAILED",
                       title="UC agent services 목록을 읽지 못했습니다")
        out.extend((r or {}).get("agent_services") or [])
        page = (r or {}).get("next_page_token")
        if not page:
            break
    return out


async def connection_of(token: str | None, name: str) -> dict:
    return await _dbx(token, "GET", f"/api/2.1/unity-catalog/connections/{name.removeprefix('connections/')}",
                      code="CONNECTION_READ_FAILED", title="UC 연결을 읽지 못했습니다")


def svc_view(s: dict, conn: dict | None = None) -> dict:
    """agent service (+ its connection) → registry/external item."""
    full = svc_full(s.get("name") or "")
    meta = parse_mark(s.get("comment"))
    cfg = s.get("config") or {}
    cname = ((cfg.get("source_connection") or {}).get("name") or "").removeprefix("connections/")
    opts = (conn or {}).get("options") or {}
    host = opts.get("host") or ""
    card_url = meta.get("card") or (host and A.card_url_of(host.rstrip("/") + (cfg.get("base_path") or "").rstrip("/")))
    return {"id": f"uc:{full}", "kind": "a2a", "full_name": full, "name": full.split(".")[-1],
            "display_name": meta.get("name") or full.split(".")[-1], "description": meta.get("description") or "",
            "connection": cname, "base_path": cfg.get("base_path"), "card_url": card_url or None,
            "auth": meta.get("auth") or ("databricks" if _is_databricks_host(host) else "connection"),
            "internal_agent": meta.get("agent"), "created_by": s.get("created_by"),
            "source": "uc_agent_service", "link": _ws(f"/explore/data/{full.replace('.', '/')}")}


def _is_databricks_host(host: str) -> bool:
    h = (host or "").lower()
    return h.endswith(".databricksapps.com") or h.endswith(".cloud.databricks.com") or ".azuredatabricks.net" in h


def _ws(path: str) -> str:
    from backend.modules import skills as sk

    return sk.workspace_url(path)


async def read_card(url: str, token: str | None = None, *, fresh: bool = False) -> dict:
    """Live card read, 10-minute memory cache (never stored)."""
    key = A.card_url_of(url)
    hit = _CARDS.get(key)
    if hit and not fresh and time.monotonic() - hit[0] < CARD_TTL_S:
        return hit[1]
    c = await asyncio.to_thread(lambda: A.A2AClient(key, token=token, timeout=20).card())
    _CARDS[key] = (time.monotonic(), c)
    return c


# ═══════════════════════════════════════════════════════════════════════════════
# 외부 A2A 에이전트 — 등록 (UC connection + agent service EXTERNAL) · 목록 · 카드 · 호출
# ═══════════════════════════════════════════════════════════════════════════════
class ExternalIn(BaseModel):
    card_url: str = Field(pattern=r"^https://", max_length=500)
    name: str | None = Field(default=None, max_length=40, description="UC 이름(소문자 · 숫자 · 밑줄), 비우면 카드 이름")
    project_key: str | None = None
    display_name: str | None = Field(default=None, max_length=80)
    description: str | None = Field(default=None, max_length=800)
    auth: str = Field(default="none", pattern=r"^(none|bearer|oauth_m2m|databricks)$")
    bearer_token: str | None = Field(default=None, repr=False)
    client_id: str | None = None
    client_secret: str | None = Field(default=None, repr=False)
    token_endpoint: str | None = None
    oauth_scope: str | None = None
    groups: list[str] = Field(default_factory=list, description="EXECUTE 받을 그룹 (비우면 등록자만)")


def connection_body_for(name: str, endpoint_url: str, b: ExternalIn, comment: str) -> dict:
    """UC HTTP connection = 주소 + 인증 원본. ``databricks`` / ``none`` → bearer_token "none" (호출 때 사용자 토큰 또는
    인증 없음), ``bearer`` · ``oauth_m2m`` → 비밀은 UC 연결에만."""
    from urllib.parse import urlparse

    u = urlparse(endpoint_url)
    if u.scheme != "https" or not u.hostname:
        raise Problem(400, "INVALID_URL", "https 주소만 등록할 수 있습니다")
    opts: dict[str, str] = {"host": f"https://{u.hostname}", "port": str(u.port or 443), "base_path": u.path or "/"}
    if b.auth == "bearer":
        if not b.bearer_token:
            raise Problem(400, "TOKEN_REQUIRED", "토큰이 필요합니다")
        opts["bearer_token"] = b.bearer_token
    elif b.auth == "oauth_m2m":
        if not (b.client_id and b.client_secret and b.token_endpoint):
            raise Problem(400, "OAUTH_REQUIRED", "client id · secret · 토큰 주소가 필요합니다")
        opts |= {"client_id": b.client_id, "client_secret": b.client_secret, "token_endpoint": b.token_endpoint,
                 "oauth_scope": b.oauth_scope or ""}
    else:
        opts["bearer_token"] = "none"
    return {"name": name, "connection_type": "HTTP", "options": opts, "comment": comment}


async def _target_schema(x: Ctx, project_key: str | None, *, owner_only: bool = True) -> tuple[str, dict | None]:
    st = get_state()
    p = None
    if project_key:
        async with st.engine.connect() as conn:
            p = await repo.get_project(conn, project_key)
        if p is None:
            raise not_found("과제")
    roles = project_roles(x, p) if p else set()
    if not (x.is_admin or roles & ({"owners"} if owner_only else {"owners", "developers"})):
        raise forbidden("플랫폼 관리자나 과제 오너만 등록할 수 있습니다")
    sch = st.settings.project_schema(p["key"]) if p else st.settings.platform_schema
    return f"{st.settings.catalog}.{sch}", p


async def grant_execute(token: str | None, full: str, groups: list[str]) -> list[str]:
    if not groups:
        return []
    await _dbx(token, "PATCH", f"/api/2.1/unity-catalog/permissions/AGENT_SERVICE/{full}",
               body={"changes": [{"principal": g, "add": ["EXECUTE"]} for g in groups]},
               code="AGENT_SERVICE_GRANT_FAILED", title="agent service 권한을 주지 못했습니다")
    return groups


async def register_external(x: Ctx, b: ExternalIn) -> dict:
    """Card read → UC HTTP connection → UC agent service EXTERNAL (+ EXECUTE to chosen groups)."""
    schema_full, p = await _target_schema(x, b.project_key)
    if not await beta_on():
        raise Problem(409, "BETA_OFF", "UC agent services(Beta)가 꺼져 있습니다 — 관리 콘솔 › 엔진 정책에서 켜세요")
    token = x.caller.user_token
    probe_tok = token if b.auth == "databricks" else (b.bearer_token if b.auth == "bearer" else None)
    try:
        card = await read_card(b.card_url, probe_tok, fresh=True)
        ep = A.pick_interface(card)
    except A.A2AError as e:
        raise Problem(502, "AGENT_CARD_UNREADABLE", "에이전트 카드를 읽지 못했습니다 — 주소와 인증을 확인하세요",
                      e.message[:300]) from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "AGENT_CARD_UNREADABLE", "에이전트 카드를 읽지 못했습니다 — 주소와 인증을 확인하세요",
                      str(e)[:300]) from e
    sid = slug(b.name or card.get("name") or "agent")
    full = f"{schema_full}.{sid}"
    cname = f"{schema_full.split('.')[-1]}_a2a_{sid}"[:60]
    display = (b.display_name or card.get("name") or sid)[:80]
    desc = (b.description or card.get("description") or "")[:600]
    comment = mark_comment(desc, card=A.card_url_of(b.card_url), auth=b.auth, name=display.replace(" ", "_"))
    from urllib.parse import urlparse

    base_path = urlparse(ep["url"]).path or "/"
    secrets = [b.bearer_token, b.client_secret]
    await _dbx(token, "POST", "/api/2.1/unity-catalog/connections", body=connection_body_for(cname, ep["url"], b, comment),
               secrets=secrets, code="CONNECTION_FAILED", title="UC 연결을 만들지 못했습니다")
    svc = {"agent_service_type": "AGENT_SERVICE_TYPE_EXTERNAL", "comment": comment,
           "config": {"source_connection": {"name": f"connections/{cname}"}, "base_path": base_path}}
    await _dbx(token, "POST", "/api/2.1/unity-catalog/agent-services",
               query={"parent": f"schemas/{schema_full}", "agent_service_id": sid}, body=svc,
               code="AGENT_SERVICE_FAILED", title="UC agent service 를 등록하지 못했습니다")
    granted = await grant_execute(token, full, b.groups)
    st = get_state()
    async with st.engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="a2a.external.register", target_type="agent_service",
                           target_id=full, project_id=p["id"] if p else None,
                           detail={"card_url": b.card_url, "auth": b.auth, "connection": cname, "groups": granted})
    return {"id": f"uc:{full}", "full_name": full, "connection": cname, "name": card.get("name"),
            "protocol_version": ep["version"], "skills": [s.get("name") for s in card.get("skills") or []],
            "granted": granted, "links": {"agent_service": _ws(f"/explore/data/{full.replace('.', '/')}"),
                                          "connection": _ws(f"/explore/connections/{cname}")}}


@router.post("/external", status_code=201, operation_id="a2a_external_register")
async def external_register(body: ExternalIn, x: Ctx = Depends(ctx)):
    return await register_external(x, body)


async def legacy_external(x: Ctx) -> list[dict]:
    """Earlier registrations in the app table (read-only, shown until moved to agent services)."""
    try:
        from sqlalchemy import select

        from backend.modules.hub_access import can_use, external_agents
    except ImportError:
        return []
    try:
        async with get_state().engine.connect() as conn:
            rows = repo.rows((await conn.execute(select(external_agents).where(external_agents.c.status == "active"))).all())
    except Exception:  # noqa: BLE001 — table not migrated
        return []
    return [{"id": f"ext-{r['id']}", "kind": "a2a", "full_name": None, "name": r["name"], "display_name": r["display_name"],
             "description": r["description"], "connection": None, "card_url": r["card_url"], "auth": "none",
             "provider": r.get("provider"), "created_by": r["created_by"], "source": "app_legacy", "link": None}
            for r in rows if not r["allowed_groups"] or can_use(x, r["allowed_groups"])]


async def external_items(x: Ctx) -> tuple[list[dict], list[dict]]:
    """(items, source status). UC agent services first, legacy app rows after."""
    status, items = [], []
    try:
        svcs = await list_agent_services(x.caller.user_token)
        conns = await asyncio.gather(*[_safe_conn(x.caller.user_token, s) for s in svcs])
        items = [svc_view(s, c) for s, c in zip(svcs, conns)]
        status.append({"source": "uc_agent_services", "ok": True, "count": len(items)})
    except Problem as e:
        status.append({"source": "uc_agent_services", "ok": False, "error": f"{e.title}: {e.detail}"[:300]})
    leg = await legacy_external(x)
    status.append({"source": "app_legacy", "ok": True, "count": len(leg)})
    return items + leg, status


async def _safe_conn(token: str | None, s: dict) -> dict | None:
    cname = (((s.get("config") or {}).get("source_connection") or {}).get("name") or "")
    if not cname:
        return None
    try:
        return await connection_of(token, cname)
    except Problem:
        return None  # caller lacks USE CONNECTION/BROWSE — still listed, card URL from comment


@router.get("/external", operation_id="a2a_external_list")
async def external_list(x: Ctx = Depends(ctx)):
    items, status = await external_items(x)
    return {"items": items, "sources": status}


async def find_external(x: Ctx, ref: str) -> dict:
    items, _ = await external_items(x)
    want = ref if ref.startswith(("uc:", "ext-")) else f"uc:{svc_full(ref)}"
    hit = next((i for i in items if i["id"] == want), None)
    if hit is None:
        raise not_found("외부 에이전트 (UC EXECUTE 권한이 없거나 등록되지 않음)")
    return hit


@router.get("/external/{ref}/card", operation_id="a2a_external_card")
async def external_card(ref: str, fresh: bool = False, x: Ctx = Depends(ctx)):
    e = await find_external(x, ref)
    if not e.get("card_url"):
        raise Problem(409, "CARD_URL_UNKNOWN", "카드 주소를 알 수 없습니다 (연결 읽기 권한 확인)")
    try:
        c = await read_card(e["card_url"], x.caller.user_token if e["auth"] == "databricks" else None, fresh=fresh)
    except Exception as ex:  # noqa: BLE001
        raise Problem(502, "AGENT_CARD_UNREADABLE", "에이전트 카드를 읽지 못했습니다", str(ex)[:300]) from ex
    return {"item": e, "card": A.card_summary(c), "raw": c}


# ── 호출 ──────────────────────────────────────────────────────────────────────────────────
class CallIn(BaseModel):
    agent: str = Field(min_length=3, max_length=500, description="uc:<c.s.id> · ext-<id> · hub://<id> · https 카드 주소")
    message: str = Field(default="", max_length=16000)
    context_id: str | None = None
    task_id: str | None = None
    data: Any = None


def _user_ws(token: str | None):
    from backend.modules import skills as sk

    return sk.DBX._user(token)


async def call(x: Ctx, agent: str, message: str, context_id: str | None = None, task_id: str | None = None,
               data: Any = None) -> dict:
    """One A2A call from the shell (canvas preview · tests · 연결 시험). Same shape as harness.a2a.a2a_call:
    {state, state_label, text, output, task_id, context_id, artifacts, status_text, status_data, needs_input, agent}."""
    token = x.caller.user_token
    if agent.startswith("hub://"):
        aid = agent.removeprefix("hub://")
        resume = None
        if task_id:
            prev = TASKS.get(task_id) or {}
            r = decisions_from(message, data)
            if r is None:
                raise Problem(400, "DECISION_REQUIRED", "승인 대기 작업에는 approve · reject 로 답하세요")
            resume = expand_decisions(r, prev.get("interrupt"))
            context_id = context_id or prev.get("context_id")
        d = await run_to_end(x, aid, message, session_id=context_id, resume=resume, channel="a2a")
        res = A.parse_task(task_from_done(d))
        return res.as_dict() | {"agent": aid, "trace_id": d.get("trace_id")}
    if agent.startswith(("uc:", "ext-", "agent-services/")):
        e = await find_external(x, agent)
        if e["source"] == "uc_agent_service" and e["auth"] not in ("databricks", "none") and e.get("connection"):
            ws = _user_ws(token)
            http = A.uc_connection_http(ws, e["connection"])
            tok = None
        else:
            http, tok = None, (token if e["auth"] == "databricks" else None)
        url = e.get("card_url")
        if not url:
            raise Problem(409, "CARD_URL_UNKNOWN", "카드 주소를 알 수 없습니다")
        try:
            card = await read_card(url, tok) if http is None else None
        except Exception as ex:  # noqa: BLE001
            raise Problem(502, "AGENT_CARD_UNREADABLE", "에이전트 카드를 읽지 못했습니다", str(ex)[:300]) from ex
        target = url
    elif agent.startswith("https://"):
        if not x.is_admin:
            raise forbidden("등록하지 않은 주소는 관리자만 시험할 수 있습니다 — 연결 › 외부 에이전트로 먼저 등록하세요")
        http, tok, card, target = None, None, None, agent
    else:
        raise Problem(400, "AGENT_REF_INVALID", "agent 는 uc:<이름> · ext-<id> · hub://<id> · https 주소 중 하나")
    try:
        r = await asyncio.to_thread(A.a2a_call, target, message, context_id=context_id, task_id=task_id, data=data,
                                    auth=tok, card=card, http=http)
    except A.A2AError as ex:
        raise Problem(502, "A2A_CALL_FAILED", "외부 에이전트 호출에 실패했습니다", f"{ex.code}: {ex.message}"[:400]) from ex
    except Exception as ex:  # noqa: BLE001
        raise Problem(502, "A2A_CALL_FAILED", "외부 에이전트 호출에 실패했습니다", f"{type(ex).__name__}: {str(ex)[:300]}") from ex
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="a2a.external.call", target_type="a2a_agent", target_id=agent[:200],
                           detail={"state": r["state"], "task_id": r.get("task_id")})
    return r


@router.post("/call", operation_id="a2a_call")
async def call_api(body: CallIn, x: Ctx = Depends(ctx)):
    return await call(x, body.agent, body.message, body.context_id, body.task_id, body.data)


# ═══════════════════════════════════════════════════════════════════════════════
# 내 에이전트 공개 — 엔드포인트 안내 + UC agent service 등록 (Catalog Explorer · 레지스트리 노출)
# ═══════════════════════════════════════════════════════════════════════════════
def how_to(ep: dict, tool: str) -> dict:
    return {
        "curl_card": f"curl -H \"Authorization: Bearer $(databricks auth token | jq -r .access_token)\" {ep['card']}",
        "curl_send": ("curl -X POST -H 'Content-Type: application/json' -H 'A2A-Version: 1.0' "
                      "-H \"Authorization: Bearer $TOKEN\" " + ep["jsonrpc"] +
                      " -d '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"SendMessage\",\"params\":{\"message\":"
                      "{\"messageId\":\"m1\",\"role\":\"ROLE_USER\",\"parts\":[{\"text\":\"안녕하세요\"}]}}}'"),
        "python": ("from harness.a2a import a2a_call\n"
                   f"r = a2a_call(\"{ep['card']}\", \"안녕하세요\", auth=TOKEN)\nprint(r['text'])"),
        "mcp_config": {"mcpServers": {tool: {"type": "http", "url": ep["mcp"],
                                             "headers": {"Authorization": "Bearer ${DATABRICKS_TOKEN}"}}}},
        "spec_tool": {"kind": "a2a", "id": tool, "agent": ep["card"]},
    }


async def _published_svc(x: Ctx, agent_id: str) -> dict | None:
    try:
        svcs = await list_agent_services(x.caller.user_token)
    except Problem:
        return None
    for s in svcs:
        if parse_mark(s.get("comment")).get("agent") == agent_id:
            return s
    return None


@router.get("/agents/{agent_id}/publish", operation_id="a2a_publish_status")
async def publish_status(agent_id: str, request: Request, x: Ctx = Depends(ctx)):
    a, v, _ = await resolve_agent(x, agent_id)
    ep = endpoints(public_base(request), agent_id)
    s = await _published_svc(x, agent_id) if await beta_on() else None
    return {"agent_id": agent_id, "display_name": a["display_name"], "semver": v["semver"], "endpoints": ep,
            "protocol": {"a2a": A.PROTOCOL_VERSION, "a2a_compat": [A.LEGACY_VERSION], "mcp": MCP_VERSIONS[-1],
                         "bindings": ["JSONRPC", "HTTP+JSON"]},
            "auth": "Databricks OAuth (사용자 U2M · 서비스 주체 M2M) — 셸 앱 CAN_USE + 과제 그룹",
            "registered": bool(s), "agent_service": svc_full(s["name"]) if s else None,
            "how_to": how_to(ep, tool_name_for(a)),
            "beta_agent_services": await beta_on()}


class PublishIn(BaseModel):
    groups: list[str] = Field(default_factory=list, description="EXECUTE 받을 그룹 — 비우면 과제 users 그룹")


@router.post("/agents/{agent_id}/publish", status_code=201, operation_id="a2a_publish")
async def publish(agent_id: str, body: PublishIn, request: Request, x: Ctx = Depends(ctx)):
    """Register this agent's A2A endpoint as a UC agent service (EXTERNAL → the shell gateway) so it shows in Catalog
    Explorer and the registry; who may *see* it follows EXECUTE, who may *call* it still follows the project groups."""
    a, v, _ = await resolve_agent(x, agent_id)
    schema_full, p = await _target_schema(x, a["project_key"])
    if not await beta_on():
        raise Problem(409, "BETA_OFF", "UC agent services(Beta)가 꺼져 있습니다 — 관리 콘솔 › 엔진 정책에서 켜세요")
    if await _published_svc(x, agent_id):
        raise Problem(409, "ALREADY_PUBLISHED", "이미 UC 에 공개 등록한 에이전트입니다")
    ep = endpoints(public_base(request), agent_id)
    sid = slug(f"a2a_{a['name']}")
    full = f"{schema_full}.{sid}"
    cname = f"{schema_full.split('.')[-1]}_{sid}"[:60]
    comment = mark_comment(a.get("description") or a["display_name"], card=ep["card"], auth="databricks",
                           agent=agent_id, name=a["display_name"].replace(" ", "_"))
    b = ExternalIn(card_url=ep["card"], auth="databricks")
    await _dbx(x.caller.user_token, "POST", "/api/2.1/unity-catalog/connections",
               body=connection_body_for(cname, ep["jsonrpc"], b, comment), code="CONNECTION_FAILED",
               title="UC 연결을 만들지 못했습니다")
    await _dbx(x.caller.user_token, "POST", "/api/2.1/unity-catalog/agent-services",
               query={"parent": f"schemas/{schema_full}", "agent_service_id": sid},
               body={"agent_service_type": "AGENT_SERVICE_TYPE_EXTERNAL", "comment": comment,
                     "config": {"source_connection": {"name": f"connections/{cname}"},
                                "base_path": f"/api/a2a/agents/{agent_id}"}},
               code="AGENT_SERVICE_FAILED", title="UC agent service 를 등록하지 못했습니다")
    groups = body.groups or ([f"agt-{p['key']}-users"] if p else [])
    granted = await grant_execute(x.caller.user_token, full, groups)
    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action="a2a.publish", target_type="agent", target_id=agent_id,
                           detail={"agent_service": full, "connection": cname, "groups": granted})
    return {"agent_service": full, "connection": cname, "endpoints": ep, "granted": granted,
            "links": {"agent_service": _ws(f"/explore/data/{full.replace('.', '/')}")}}


# ═══════════════════════════════════════════════════════════════════════════════
# 통합 레지스트리 — 허브 에이전트 · 외부 A2A · MCP 서버 · 스킬 (합쳐 보여 주기만)
# ═══════════════════════════════════════════════════════════════════════════════
REGISTRY_KINDS = ("agent", "a2a", "mcp", "skill")


def _match(q: str | None, *fields: Any) -> bool:
    if not q:
        return True
    hay = " ".join(str(f or "") for f in fields).lower()
    return all(t in hay for t in q.lower().split())


async def _reg_agents(x: Ctx, base: str) -> list[dict]:
    from backend.modules.hub_access import cards

    out = []
    for c in (await cards(None, x))["items"]:
        if c["source"] != "internal":
            continue
        ep = endpoints(base, c["id"])
        out.append({"kind": "agent", "id": c["id"], "name": c["name"], "display_name": c["display_name"],
                    "description": c["description"], "source": "hub", "provider": c.get("project_name"),
                    "access": c["access"], "category": c.get("category"), "link": f"#/hub/{c['id']}",
                    "call": {"hub": f"hub://{c['id']}", "a2a_card": ep["card"], "mcp": ep["mcp"]} if c["access"] == "ok" else None})
    return out


async def _reg_a2a(x: Ctx) -> list[dict]:
    items, _ = await external_items(x)
    return [{"kind": "a2a", "id": i["id"], "name": i["name"], "display_name": i["display_name"],
             "description": i["description"], "source": i["source"], "provider": i.get("provider") or i.get("created_by"),
             "access": "ok", "link": i.get("link"), "internal_agent": i.get("internal_agent"),
             "call": {"a2a": i["id"], "card_url": i.get("card_url")}} for i in items]


async def _reg_mcp(x: Ctx) -> list[dict]:
    r = await _dbx(x.caller.user_token, "GET", "/api/2.1/unity-catalog/mcp-services", query={"page_size": 200},
                   code="MCP_SERVICES_FAILED", title="UC MCP services 목록을 읽지 못했습니다")
    out = []
    for s in (r or {}).get("mcp_services") or []:
        full = (s.get("name") or "").removeprefix("mcp-services/")
        out.append({"kind": "mcp", "id": f"mcp:{full}", "name": full.split(".")[-1], "display_name": full.split(".")[-1],
                    "description": s.get("comment") or "", "source": "uc_mcp_service", "provider": full.rsplit(".", 1)[0],
                    "access": "ok", "link": _ws(f"/explore/data/{full.replace('.', '/')}"),
                    "call": {"mcp_service": full, "url": _ws(f"/api/2.0/mcp/services/{full.replace('.', '/')}")}})
    return out


async def _reg_skills(x: Ctx) -> list[dict]:
    from backend.modules.skills import build_library

    out = []
    for s in await build_library(x):
        out.append({"kind": "skill", "id": f"skill:{s.get('ref') or s.get('id')}", "name": s.get("name"),
                    "display_name": s.get("name"), "description": s.get("description") or "",
                    "source": "uc_skill" if s.get("ref") else "skill_library", "provider": s.get("scope"),
                    "access": "ok", "status": s.get("status"), "link": f"#/skills/{s.get('id')}" if s.get("id") else None,
                    "call": {"skill_ref": s.get("ref")}})
    return out


@router.get("/registry", operation_id="a2a_registry")
async def registry(request: Request, q: str | None = None, kinds: str | None = None, x: Ctx = Depends(ctx)):
    """One search over native registries. Each source fails alone (reported in ``sources``)."""
    want = [k for k in (kinds.split(",") if kinds else REGISTRY_KINDS) if k in REGISTRY_KINDS]
    base = public_base(request)
    fns = {"agent": lambda: _reg_agents(x, base), "a2a": lambda: _reg_a2a(x), "mcp": lambda: _reg_mcp(x),
           "skill": lambda: _reg_skills(x)}
    got = await asyncio.gather(*[fns[k]() for k in want], return_exceptions=True)
    items, sources = [], []
    published = set()
    for k, g in zip(want, got):
        if isinstance(g, BaseException):
            sources.append({"kind": k, "ok": False, "error": getattr(g, "title", None) or str(g)[:200]})
            continue
        sources.append({"kind": k, "ok": True, "count": len(g)})
        for i in g:
            if i.get("internal_agent"):
                published.add(i["internal_agent"])
        items.extend(i for i in g if _match(q, i.get("name"), i.get("display_name"), i.get("description"),
                                            i.get("provider")))
    for i in items:
        if i["kind"] == "agent":
            i["a2a_published"] = i["id"] in published
    counts = {k: sum(1 for i in items if i["kind"] == k) for k in want}
    return {"items": items, "counts": counts, "sources": sources}
