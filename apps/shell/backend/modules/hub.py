"""/api/hub — published agents · harness view · chat (SSE relay) · feedback (plan 6.2, harness spec 5.5)."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agent_spec.profiles import LABELS, resolve
from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem, forbidden, not_found
from backend.runtime_client import RuntimeError_, text_of_delta
from backend.state import get_state
from backend.modules.hub_access import examples_of
from platform_core import audit

router = APIRouter(prefix="/api/hub", tags=["hub"])


def can_use(x: Ctx, allowed_groups: list[str] | None) -> bool:
    return x.is_admin or bool(set(allowed_groups or []) & set(x.groups))


def _not_preview(r: dict) -> bool:
    return not str(r.get("runtime_id") or "").endswith("~preview") and not str(r.get("agent_id") or "").endswith("~preview")


def newest_per_agent(rows: list[dict]) -> list[dict]:
    """Rows newest first → one row per agent (an agent re-published to its own app keeps an older shared row)."""
    seen: set[str] = set()
    out = []
    for r in rows:
        k = str(r.get("id") or r.get("agent_id"))
        if k not in seen and _not_preview(r):
            seen.add(k)
            out.append(r)
    return out


async def published_all(conn) -> list[dict]:
    """Published agents on every runtime — the shared runtime, each agent's own app (runtime_id = app name) and
    imported code apps (``app:<name>``). One list for the hub, the assistant and the flow member picker."""
    return newest_per_agent(await repo.published_agents_any(conn))


def pick_placement(rows: list[dict], shared_runtime_id: str) -> dict | None:
    """Placement rows of one agent → the one that answers: active first; among those its own agent app, then the
    shared runtime, then a code app. No active row → the newest (so callers can say "배치 중")."""
    rows = [r for r in rows if _not_preview(r)]
    if not rows:
        return None
    live = [r for r in rows if r.get("active")]
    if not live:
        return rows[0]

    def rank(r: dict) -> int:
        rid = str(r.get("runtime_id") or "")
        return 2 if rid.startswith("app:") else (1 if rid == shared_runtime_id else 0)
    return sorted(live, key=rank)[0]


async def hub_placement(conn, agent_id) -> dict | None:
    """Where a published agent lives (any runtime) — replaces ``repo.any_placement`` (which only looked at the
    shared runtime and code apps, so agent-app rows with runtime_id = app name were missed — J 보고)."""
    from sqlalchemy import desc, select

    from platform_core.schema import placements

    rows = repo.rows((await conn.execute(select(placements).where(placements.c.agent_id == agent_id)
                                         .order_by(desc(placements.c.updated_at)))).all())
    return pick_placement(rows, get_state().settings.runtime_id)


async def _published(x: Ctx) -> list[dict]:
    st = get_state()
    async with st.engine.connect() as conn:
        items = await published_all(conn)
    return items


def authoring_mode_of(spec: dict | None) -> str:
    return ((spec or {}).get("metadata") or {}).get("authoring_mode") or "nocode"


def is_code_app(pl: dict) -> bool:
    return str(pl.get("runtime_id", "")).startswith("app:")


def is_agent_app(v: dict | None) -> bool:
    """게시 Job 이 만든 에이전트 전용 앱 (설계 결정 앱 구성) — compiled.runtime_kind = agent_app."""
    return ((v or {}).get("compiled") or {}).get("runtime_kind") == "agent_app"


def runtime_client_for(st, v: dict, pl: dict):
    """Which Agent Runtime answers this published version: its own agent app · an imported code app · shared runtime.
    Same choice for the hub chat, feedback and A2A (one path)."""
    from backend.runtime_client import CodeAppClient, RemoteRuntimeClient

    comp = v.get("compiled") or {}
    if is_agent_app(v):
        if not comp.get("app_url"):
            raise Problem(409, "APP_URL_MISSING", "에이전트 전용 앱 주소가 아직 없습니다")
        return RemoteRuntimeClient(comp["app_url"])
    if is_code_app(pl):
        if not comp.get("app_url"):
            raise Problem(409, "APP_URL_MISSING", "가져온 코드 에이전트의 앱 주소가 없습니다")
        return CodeAppClient(comp["app_url"])
    return st.runtime


def _card(a: dict, x: Ctx, st) -> dict:
    t = st.templates.get(a.get("template_id") or "", {})
    return {"id": a["id"], "name": a["name"], "display_name": a["display_name"], "project_key": a["project_key"],
            "description": a.get("description"), "semver": a["semver"], "hub_status": a["hub_status"],
            "can_use": can_use(x, a.get("allowed_groups")),
            "runtime": "code-app" if is_code_app(a) else "shared-harness", "authoring_mode": authoring_mode_of(a.get("spec")),
            "badges": {"template_status": t.get("status_badge"), "data_class": None},
            "example_questions": examples_of(a.get("spec"), st.templates, a.get("template_id")), "published_at": a.get("published_at")}


@router.get("/agents", operation_id="hub_agents")
async def agents(q: str | None = None, project: str | None = None, x: Ctx = Depends(ctx)):
    st = get_state()
    out = []
    for a in await _published(x):
        if project and a["project_key"] != project:
            continue
        if q and q.lower() not in f"{a['name']} {a['display_name']} {a.get('description') or ''}".lower():
            continue
        card = _card(a, x, st)
        if card["can_use"]:  # 1st slice: only what the caller may use ("request access" is sprint S1)
            out.append(card)
    return {"items": out}


async def _agent_and_version(agent_id: str, x: Ctx) -> tuple[dict, dict, dict]:
    st = get_state()
    async with st.engine.connect() as conn:
        a = await repo.get_agent(conn, agent_id)
        if a is None:
            raise not_found("에이전트")
        pl = await hub_placement(conn, agent_id)
        if pl is None or not pl["active"]:
            raise Problem(404, "AGENT_NOT_PLACED", "아직 게시되지 않았거나 배치 중입니다")
        if not can_use(x, pl["allowed_groups"]):
            from backend.modules.hub_access import official_map

            if agent_id not in await official_map(conn):  # 허브 공식 = 모든 사용자 (앱 CAN_USE = 전사 그룹)
                raise Problem(403, "AGENT_ACCESS_DENIED", "이 에이전트를 쓸 권한이 없습니다")
        v = await repo.get_version(conn, pl["agent_version_id"])
    return a, v, pl


@router.get("/agents/{agent_id}", operation_id="hub_agent")
async def agent(agent_id: str, x: Ctx = Depends(ctx)):
    st = get_state()
    a, v, pl = await _agent_and_version(agent_id, x)
    t = st.templates.get(a.get("template_id") or "", {})
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, a["project_key"])
        vs = await repo.versions(conn, agent_id)
    return {"id": a["id"], "name": a["name"], "display_name": a["display_name"], "description": a["description"],
            "project_key": a["project_key"], "owner_email": p["owner_email"], "semver": v["semver"],
            "version_id": v["id"], "example_questions": examples_of(v.get("spec"), st.templates, a.get("template_id")),
            "template": {"id": t.get("id"), "name": t.get("name"), "status_badge": t.get("status_badge")},
            "experiment_id": a.get("experiment_id"), "is_builder": bool(project_roles(x, p) & {"owners", "developers"}),
            "authoring_mode": authoring_mode_of(v["spec"]),
            "runtime": "agent-app" if is_agent_app(v) else ("code-app" if is_code_app(pl) else "shared-harness"),
            "versions": [{k: vv[k] for k in ("semver", "status", "created_at")} for vv in vs]}


def harness_view(spec: dict, semver: str, spec_hash: str, agent_id: str) -> dict[str, Any]:
    """Explain a published spec part by part (harness spec 5.5). Values come from the same resolver the
    compiler uses, so the view matches what the runtime enforces."""
    s = spec["spec"]
    prof = s.get("harness", {}).get("profile", "readonly@1")
    overrides = s.get("harness", {}).get("overrides", {}) or {}
    h = resolve(prof, overrides)
    tools = s.get("tools", [])
    gated = [n for t in tools if t.get("approval") == "ask" for n in (t.get("include_tools") or [t["id"]])]
    if h.get("hitl_policy") == "all_tools":
        gated = [n for t in tools for n in (t.get("include_tools") or [t["id"]])]
    model = s.get("model", {})
    mem = s.get("memory", {}) or {}
    skills = s.get("skills", [])
    parts = [
        {"part": "loop", "label": "루프 한도",
         "summary": f"최대 {h['max_steps']}단계 · 모델 호출 {h['model_call_limit']}회 · 도구 {h['tool_call_limit']}회 · "
                    f"결과 확인 {h['poll_call_limit']}회 · 반복 {h['repeat_detection']}회 감지",
         "values": {k: h[k] for k in ("max_steps", "model_call_limit", "tool_call_limit", "poll_call_limit",
                                      "repeat_detection", "retry", "request_timeout_s")},
         "databricks": [{"feature": "Agent Bricks · DurableAgentServer (공용 하네스 런타임)", "status": "Beta", "mode": "앱"}]},
        {"part": "model", "label": "모델",
         "summary": f"{model.get('service')} · 최대 {model.get('max_tokens', 2048)} 토큰"
                    + (f" · 온도 {model['temperature']}" if model.get("temperature") is not None else " · 온도 모델 기본값"),
         "databricks": [{"feature": "Unity AI Gateway 모델 서비스 (과제별)", "status": "GA", "mode": "기본"}]},
        {"part": "context", "label": "지침 · 맥락",
         "summary": "프롬프트 저장소 운영 별칭 (게시 시점 버전 고정) · 고정 지시 → 스킬 목록 → 도구 순서",
         "databricks": [{"feature": "MLflow Prompt Registry", "status": "Beta", "mode": "연동"}]},
        {"part": "skills", "label": "스킬",
         "summary": ", ".join(sk["ref"].split(".")[-1] for sk in skills) + " (필요할 때 불러옴)" if skills else "스킬 없음",
         "items": skills, "databricks": [{"feature": "UC Skills · Skills MCP", "status": "Beta", "mode": "연동"}]},
        {"part": "tools", "label": "도구",
         "summary": " · ".join(f"{t['id']} — {', '.join(t.get('include_tools') or [])} · "
                               f"{'요청 사용자 권한' if t.get('auth', 'user') == 'user' else '앱 권한'} · {t.get('risk', 'read')}"
                               for t in tools) or "도구 없음",
         "items": tools, "databricks": [{"feature": "Managed MCP (Genie One)", "status": "Public Preview", "mode": "기본"}]},
        {"part": "hitl", "label": "사람 승인",
         "summary": (f"승인 후 실행: {', '.join(gated)} · {h.get('hitl_expires_min')}분 만료" if gated
                     else "승인이 필요한 도구 없음 (위험 도구는 자동으로 승인 필요)"),
         "values": {"policy": h.get("hitl_policy"), "gated_tools": gated},
         "databricks": [{"feature": "LangGraph 사람 승인 미들웨어 + 세션 저장소 재개", "status": "Beta", "mode": "기본"}]},
        {"part": "memory", "label": "기억",
         "summary": f"대화 이어 가기 {'켬' if h.get('session_memory', True) and mem.get('session', True) else '끔'}"
                    f" · 장기 기억 {mem.get('long_term', 'off')} · 보존 {mem.get('retention_days', 90)}일",
         "databricks": [{"feature": "Agent sessions (세션 저장소)", "status": "Beta", "mode": "기본"}]},
        {"part": "subagents", "label": "하위 에이전트",
         "summary": " · ".join(f"{t['id']} — {'배치된 에이전트' if t['kind'] == 'a2a' else '데이터 질문 에이전트'}"
                               for t in tools if t.get("kind") in ("a2a", "genie_agent")) or "맡기는 에이전트 없음",
         "databricks": []},
        {"part": "observability", "label": "관측",
         "summary": "모든 대화 트레이스 기록 · 에이전트 전용 실험 · UC 트레이스 테이블 · 피드백은 같은 트레이스에",
         "databricks": [{"feature": "MLflow Tracing (UC 트레이스 위치)", "status": "GA", "mode": "연동"}]},
        {"part": "governance", "label": "정책 · 권한",
         "summary": f"정책 등급 {s.get('policy', {}).get('tier', 'std')} · 과제 그룹만 사용 · 도구 · 모델은 요청 사용자 권한",
         "databricks": [{"feature": "Unity Catalog 권한 · Apps 사용자 권한 대행", "status": "GA", "mode": "연동"}]},
        {"part": "release", "label": "게시 · 배포",
         "summary": f"공용 런타임 배치 · 버전 {semver} · 채널 {', '.join(s.get('channels', ['hub-chat']))}",
         "databricks": [{"feature": "Lakeflow Jobs (게시 Job)", "status": "GA", "mode": "기본"}]},
    ]
    label = LABELS.get(prof, (prof, ""))
    return {"agent_id": agent_id, "semver": semver, "spec_hash": spec_hash,
            "profile": {"id": prof, "label": label[0], "description": label[1], "overrides": overrides},
            "parts": parts, "warnings": []}


@router.get("/agents/{agent_id}/harness", operation_id="hub_agent_harness")
async def agent_harness(agent_id: str, x: Ctx = Depends(ctx)):
    a, v, pl = await _agent_and_version(agent_id, x)
    return harness_view(v["spec"], v["semver"], v["spec_hash"], agent_id)


@router.get("/me/turns", operation_id="hub_my_turns")
async def my_turns(x: Ctx = Depends(ctx)):
    from sqlalchemy import desc, select

    from platform_core.schema import agents as agents_t
    from platform_core.schema import chat_turns

    st = get_state()
    q = (select(chat_turns, agents_t.c.display_name.label("agent_display_name"))
         .join(agents_t, agents_t.c.id == chat_turns.c.agent_id)
         .where(chat_turns.c.user_email == x.email).order_by(desc(chat_turns.c.created_at)).limit(100))
    async with st.engine.connect() as conn:
        items = repo.rows((await conn.execute(q)).all())
    return {"items": items}


def group_sessions(turns: list[dict], limit: int = 30) -> list[dict]:
    """My turns (newest first) → one row per session: title = first question, last time, turn count, last status.
    Contract for 홈 '이어서 하기' (트랙 I) and the hub chat history list."""
    out: dict[str, dict] = {}
    for t in turns:
        sid = t.get("session_id")
        if not sid:
            continue
        s = out.get(sid)
        if s is None:
            s = out[sid] = {"session_id": sid, "agent_id": str(t.get("agent_id")), "agent_display_name": t.get("agent_display_name"),
                            "last_at": t.get("created_at"), "last_status": t.get("status"), "turns": 0, "title": ""}
        s["turns"] += 1
        q = t.get("question_preview") or ""
        if q and not q.startswith("[resume]"):
            s["title"] = q[:80]  # turns are newest first → the last assignment is the first question
    return list(out.values())[:limit]


@router.get("/me/sessions", operation_id="hub_my_sessions")
async def my_sessions(agent_id: str | None = None, limit: int = 30, x: Ctx = Depends(ctx)):
    """내 대화 목록 (에이전트별 또는 전체) — 원본 = hub.chat_turns (셸이 턴마다 남기는 미리보기 · 트레이스 링크)."""
    from sqlalchemy import desc, select

    from platform_core.schema import agents as agents_t
    from platform_core.schema import chat_turns

    q = (select(chat_turns, agents_t.c.display_name.label("agent_display_name"))
         .join(agents_t, agents_t.c.id == chat_turns.c.agent_id)
         .where(chat_turns.c.user_email == x.email).order_by(desc(chat_turns.c.created_at)).limit(500))
    if agent_id:
        q = q.where(chat_turns.c.agent_id == uuid.UUID(agent_id))
    async with get_state().engine.connect() as conn:
        items = repo.rows((await conn.execute(q)).all())
    return {"items": group_sessions(items, max(1, min(limit, 100)))}


@router.get("/me/sessions/{session_id}", operation_id="hub_my_session")
async def my_session(session_id: str, x: Ctx = Depends(ctx)):
    """한 대화의 턴들 (오래된 것 먼저) — 대화 이어 가기 때 화면에 앞 턴을 다시 보여 줌. 본인 대화만."""
    from sqlalchemy import asc, and_, select

    from platform_core.schema import chat_turns

    q = (select(chat_turns).where(and_(chat_turns.c.session_id == session_id, chat_turns.c.user_email == x.email))
         .order_by(asc(chat_turns.c.created_at)).limit(200))
    async with get_state().engine.connect() as conn:
        items = repo.rows((await conn.execute(q)).all())
    return {"session_id": session_id, "items": [
        {k: t.get(k) for k in ("id", "agent_id", "question_preview", "answer_preview", "status", "trace_id", "latency_ms",
                               "feedback_value", "interrupt", "created_at")} for t in items]}


class ChatIn(BaseModel):
    message: str = Field(default="", max_length=8000)
    session_id: str | None = None
    resume: dict | None = None


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/agents/{agent_id}/chat", operation_id="hub_chat")
async def chat(agent_id: str, body: ChatIn, x: Ctx = Depends(ctx)):
    st = get_state()
    if not body.message.strip() and body.resume is None:
        raise Problem(400, "EMPTY_MESSAGE", "메시지를 입력하세요")
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행이 꺼져 있어 대화할 수 없습니다")
    a, v, pl = await _agent_and_version(agent_id, x)
    client = runtime_client_for(st, v, pl)
    if is_agent_app(v):  # 앱이 멈춰 있으면 대화 잠금 (목업 agDown — 관리 › 에이전트 앱 상태와 같은 값)
        from backend.modules.hub_access import app_state_of

        app = await app_state_of(v.get("compiled") or {})
        if app and app["down"]:
            raise Problem(409, "AGENT_APP_DOWN", "지금 쓸 수 없습니다 — 에이전트 앱이 " + ("멈춰 있습니다" if app["state"] == "stopped" else "오류 상태입니다"),
                          app.get("detail") or "", app=app)
    session_id = body.session_id or f"s-{uuid.uuid4()}"
    agent_ref = f"{agent_id}@{v['semver']}"
    question = body.message if body.resume is None else f"[resume] {json.dumps(body.resume, ensure_ascii=False)[:200]}"
    async with st.engine.begin() as conn:
        turn = await repo.create_turn(conn, agent_id=agent_id, agent_version_id=v["id"], session_id=session_id,
                                      user_email=x.email, question_preview=question[:500], status="running")

    started_ms = int(time.time() * 1000)

    async def gen():
        t0 = time.monotonic()
        answer, trace_id, status, err = [], None, "completed", None
        last_msg_id = None  # interim AI messages (before tool calls) are separated by a blank line
        pending = None
        yield sse("turn", {"turn_id": turn["id"], "session_id": session_id, "agent_ref": agent_ref})
        try:
            async for ev in client.stream(agent_ref=agent_ref, message=body.message, session_id=session_id,
                                              user_token=x.caller.user_token, resume=body.resume):
                if ev.type == "delta":
                    text = text_of_delta(ev.data.get("content"))
                    if text:
                        mid = ev.data.get("id")
                        if answer and mid and last_msg_id and mid != last_msg_id:
                            text = "\n\n" + text
                        last_msg_id = mid or last_msg_id
                        answer.append(text)
                        yield sse("delta", {"content": text})
                elif ev.type == "interrupt":
                    pending = {"id": ev.data.get("id"), "value": ev.data.get("value")}
                    yield sse("interrupt", pending)
                elif ev.type == "trace":
                    trace_id = ev.data.get("trace_id")
                    if not trace_id and is_code_app(pl) and pl.get("experiment_id"):
                        import asyncio

                        trace_id = await asyncio.to_thread(find_code_trace, pl["experiment_id"], started_ms, body.message)
                    status = ev.data.get("status") or status
                    yield sse("trace", {"trace_id": trace_id, "status": status})
                elif ev.type == "error" or ev.data.get("error"):
                    e = ev.data.get("error") or ev.data
                    err = {"code": str(e.get("code", "RUNTIME_ERROR")), "message": str(e.get("message", ""))[:500]}
                    yield sse("error", err)
        except RuntimeError_ as e:
            err = {"code": e.code, "message": str(e)}
            yield sse("error", err)
        except Exception as e:  # noqa: BLE001
            err = {"code": "RUNTIME_ERROR", "message": f"{type(e).__name__}: {str(e)[:300]}"}
            yield sse("error", err)
        latency = int((time.monotonic() - t0) * 1000)
        final = "failed" if err else status
        async with st.engine.begin() as conn:
            await repo.update_turn(conn, turn["id"], trace_id=trace_id, status=final,
                                   answer_preview="".join(answer)[:500], latency_ms=latency, interrupt=pending)
            if body.resume is not None:  # the human decision closes earlier pending approvals of this session
                from sqlalchemy import and_, update

                from platform_core.schema import chat_turns

                await conn.execute(update(chat_turns).where(and_(
                    chat_turns.c.session_id == session_id, chat_turns.c.status == "interrupted",
                    chat_turns.c.id != turn["id"])).values(status="decided", decided_at=repo.now()))
            await audit.record(conn, actor=x.email, action="hub.chat", target_type="agent", target_id=agent_id,
                               detail={"turn_id": turn["id"], "status": final, "trace_id": trace_id})
        yield sse("done", {"status": final, "latency_ms": latency, "turn_id": turn["id"], "trace_id": trace_id})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def find_code_trace(experiment_id: str, started_ms: int, question: str, attempts: int = 5, wait_s: float = 3.0) -> str | None:
    """Code apps do not return their trace id → newest trace in the app's experiment since the turn started whose
    inputs carry the question (app SP needs read on that experiment — checked at import)."""
    import mlflow

    mlflow.set_tracking_uri("databricks")
    for _ in range(attempts):
        try:
            ts = mlflow.search_traces(locations=[experiment_id], filter_string=f"trace.timestamp_ms >= {started_ms - 2000}",
                                      max_results=20, order_by=["timestamp_ms DESC"], return_type="list")
        except Exception:  # noqa: BLE001 — no permission / not found → no trace link
            return None
        for t in ts:
            if question[:200] in ((t.info.trace_metadata or {}).get("mlflow.traceInputs") or ""):
                return t.info.trace_id
        time.sleep(wait_s)
    return None


async def log_feedback_direct(trace_id: str, value: bool, comment: str | None, email: str) -> dict:
    """Code-app traces: the shell (app SP, CAN_EDIT on the app's experiment) records the same assessment the
    shared runtime records — name ``user_feedback``, human source = the caller."""
    import asyncio

    def _log():
        import mlflow
        from mlflow.entities import AssessmentSource, AssessmentSourceType

        mlflow.set_tracking_uri("databricks")
        for _ in range(10):  # traces are written asynchronously by the app
            if mlflow.get_trace(trace_id) is not None:
                break
            time.sleep(3)
        a = mlflow.log_feedback(trace_id=trace_id, name="user_feedback", value=value, rationale=comment,
                                source=AssessmentSource(source_type=AssessmentSourceType.HUMAN, source_id=email))
        return {"ok": True, "assessment_id": getattr(a, "assessment_id", None)}

    return await asyncio.to_thread(_log)


class FeedbackIn(BaseModel):
    turn_id: str
    value: bool
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/agents/{agent_id}/feedback", operation_id="hub_feedback")
async def feedback(agent_id: str, body: FeedbackIn, x: Ctx = Depends(ctx)):
    st = get_state()
    async with st.engine.connect() as conn:
        t = await repo.get_turn(conn, body.turn_id)
    if t is None or t["agent_id"] != agent_id:
        raise not_found("대화")
    if t["user_email"].lower() != x.email.lower():
        raise forbidden("본인 대화에만 의견을 남길 수 있습니다")
    if not t.get("trace_id"):
        raise Problem(409, "TRACE_NOT_READY", "트레이스가 아직 없습니다")
    async with st.engine.connect() as conn:
        pl = await hub_placement(conn, agent_id)
        tv = await repo.get_version(conn, t["agent_version_id"]) if t.get("agent_version_id") else None
    try:
        if pl is not None and is_code_app(pl) and not is_agent_app(tv):
            r = await log_feedback_direct(t["trace_id"], body.value, body.comment, x.email)
        else:  # the runtime that answered records the MLflow feedback on the same trace (agent app · shared runtime)
            client = runtime_client_for(st, tv, pl or {}) if tv else st.runtime
            r = await client.feedback(trace_id=t["trace_id"], value=body.value, comment=body.comment,
                                          user_token=x.caller.user_token or "")
    except RuntimeError_ as e:
        raise Problem(e.status if 400 <= e.status < 600 else 502, e.code, "피드백을 기록하지 못했습니다", str(e)) from e
    except Exception as e:  # noqa: BLE001 — e.g. the shell SP lacks CAN_EDIT on the code app's experiment
        raise Problem(502, "FEEDBACK_FAILED", "피드백을 기록하지 못했습니다", f"{type(e).__name__}: {str(e)[:300]}") from e
    async with st.engine.begin() as conn:
        await repo.update_turn(conn, body.turn_id, feedback_value=body.value, feedback_comment=body.comment,
                               feedback_logged=True)
        await audit.record(conn, actor=x.email, action="hub.feedback", target_type="trace", target_id=t["trace_id"],
                           detail={"value": body.value})
    return {"ok": True, "trace_id": t["trace_id"], "assessment_id": r.get("assessment_id")}
