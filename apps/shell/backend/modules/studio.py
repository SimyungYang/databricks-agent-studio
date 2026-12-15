"""/api/builder (UI v2) — 말로 만들기 초안 · 초안 미리보기(동기화 + 대화) · 말로 고치기.

Preview design (docs/impl-ui-v2.md 3장):
- The draft is published as a *separate placement* ``<agent_id>~preview`` on the same shared runtime by the
  existing publish Job in ``mode=preview`` (own experiment ``<name>__preview``, builders only, no Prompt Registry).
  The shell SP only READs the placements volume, so the write goes through the Job like a normal publish.
- Chat runs exactly like the hub: the shell forwards the caller's own token (OBO) to the runtime; the runtime
  authorizes against the preview placement's groups (owners · developers). Nothing is written to hub turns.
- Sync is keyed by the draft's spec hash: same hash → reuse, new hash → one Job run (about a minute).
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agent_spec import validate_spec
from backend import repo
from backend.deps import Ctx, ctx, project_roles, require_builder
from backend.errors import Problem, not_found
from backend.state import get_state
from platform_core import audit

router = APIRouter(prefix="/api/builder", tags=["studio"])

PREVIEW_KIND = "agent_preview"
PREVIEW_VERSION = "0.0.0"


def preview_ref(agent_id: str) -> str:
    return f"{agent_id}~preview"


def preview_spec(draft: dict) -> dict:
    """Draft → spec the preview Job compiles (fixed version; identity untouched)."""
    spec = json.loads(json.dumps(draft or {}))
    spec.setdefault("metadata", {})["version"] = PREVIEW_VERSION
    return spec


def runtime_kind(spec: dict) -> str:
    return (((spec or {}).get("spec") or {}).get("runtime") or {}).get("kind") or "shared-harness"


def preview_state(draft_hash: str | None, latest: dict | None) -> dict[str, Any]:
    """What the UI shows. ``latest`` = newest agent_preview job run (key preview:<agent>:<hash>[:retry…])."""
    if latest is None:
        return {"state": "none", "synced": False, "job_run": None}
    key_hash = (latest.get("idempotency_key") or "").split(":")[2] if latest.get("idempotency_key", "").count(":") >= 2 else None
    same = bool(draft_hash) and key_hash == draft_hash
    st = latest.get("state")
    if st == "succeeded":
        return {"state": "ready" if same else "stale", "synced": same, "job_run": latest["id"],
                "experiment_id": (latest.get("result") or {}).get("experiment_id"),
                "finished_at": latest.get("finished_at")}
    if st in ("queued", "running"):
        return {"state": "syncing" if same else "stale_syncing", "synced": False, "job_run": latest["id"]}
    return {"state": "failed" if same else "stale", "synced": False, "job_run": latest["id"],
            "error": (latest.get("error") or "")[:400]}


async def _agent_for_builder(conn, x: Ctx, agent_id: str) -> tuple[dict, dict]:
    try:
        a = await repo.get_agent(conn, agent_id)
    except Exception as e:  # noqa: BLE001 — malformed uuid
        raise not_found("에이전트") from e
    if a is None:
        raise not_found("에이전트")
    p = await repo.get_project(conn, a["project_key"])
    from backend.modules.builder import can_see_draft

    if not can_see_draft(x, p, a):  # 남의 '나만' 초안 — 미리보기 · 말로 고치기도 404
        raise not_found("에이전트")
    require_builder(x, p)
    return a, p


def _draft_hash(a: dict) -> tuple[dict, Any]:
    spec = preview_spec(a.get("draft_spec") or {})
    r = validate_spec(spec)
    return spec, r


async def _status(agent_id: str, x: Ctx) -> dict:
    st = get_state()
    async with st.engine.connect() as conn:
        a, _ = await _agent_for_builder(conn, x, agent_id)
        latest = await repo.latest_job_for(conn, PREVIEW_KIND, a["id"])
    if latest and latest["state"] in ("queued", "running"):
        from backend.reconcile import reconcile_one

        try:
            latest = await reconcile_one(st, latest)
        except Exception:  # noqa: BLE001 — Jobs API hiccup → show the stored state
            pass
    spec, r = _draft_hash(a)
    out = preview_state(r.spec_hash if r.ok else None, latest)
    out.update({"agent_ref": preview_ref(str(a["id"])), "valid": r.ok, "spec_hash": r.spec_hash,
                "errors": [e.model_dump() for e in r.errors], "supported": runtime_kind(spec) == "shared-harness"})
    return out


@router.get("/agents/{agent_id}/preview", operation_id="studio_preview_status")
async def preview_status(agent_id: str, x: Ctx = Depends(ctx)):
    return await _status(agent_id, x)


@router.post("/agents/{agent_id}/preview", status_code=202, operation_id="studio_preview_sync")
async def preview_sync(agent_id: str, x: Ctx = Depends(ctx)):
    """Bring the preview placement to the current draft (no-op when the draft hash is already placed)."""
    st = get_state()
    cur = await _status(agent_id, x)
    if not cur["supported"]:
        raise Problem(409, "PREVIEW_UNSUPPORTED", "코드 에이전트는 허브 대화로 시험합니다")
    if not cur["valid"]:
        raise Problem(422, "SPEC_INVALID", "구성에 고칠 곳이 있어 미리보기를 준비할 수 없습니다", errors=cur["errors"])
    if cur["state"] in ("ready", "syncing"):
        return cur
    async with st.engine.begin() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        spec, r = _draft_hash(a)
        key = f"preview:{a['id']}:{r.spec_hash}"
        existing = await repo.job_run_by_key(conn, key)
        if existing and existing["state"] in ("queued", "running", "succeeded"):
            return await _status(agent_id, x)
        if existing:
            key = f"{key}:retry{int(time.time())}"
        jr = await repo.create_job_run(conn, job_kind=PREVIEW_KIND, job_id=int(st.settings.publish_job_id),
                                       subject_type=PREVIEW_KIND, subject_id=a["id"], idempotency_key=key,
                                       submitted_by=x.email)
        await audit.record(conn, actor=x.email, action="agent.preview.sync", target_type="agent", target_id=str(a["id"]),
                           project_id=p["id"], detail={"spec_hash": r.spec_hash})
    params = {"spec_b64": base64.b64encode(json.dumps(r.spec, ensure_ascii=False).encode()).decode(),
              "agent_id": str(a["id"]), "agent_version_id": "preview", "runtime_id": st.settings.runtime_id,
              "mode": "preview"}
    try:
        from backend.modules.skill_discovery import discovery_param

        disc = await discovery_param(x, p, r.spec)
    except ImportError:
        disc = ""
    if disc:
        params["discovery_json"] = disc
    try:
        run_id = await asyncio.to_thread(st.jobs.run_now, int(st.settings.publish_job_id), params,
                                         str(jr["id"]).replace("-", "")[:64])
    except Exception as e:  # noqa: BLE001
        async with st.engine.begin() as conn:
            await repo.update_job_run(conn, jr["id"], state="failed", error=f"submit failed: {e}"[:2000])
        raise Problem(502, "JOB_SUBMIT_FAILED", "미리보기 준비 작업을 시작하지 못했습니다", str(e)[:300]) from e
    async with st.engine.begin() as conn:
        await repo.update_job_run(conn, jr["id"], run_id=run_id, state="queued")
    return await _status(agent_id, x)


class PreviewChatIn(BaseModel):
    message: str = Field(default="", max_length=8000)
    session_id: str | None = None
    resume: dict | None = None


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@router.post("/agents/{agent_id}/preview-chat", operation_id="studio_preview_chat")
async def preview_chat(agent_id: str, body: PreviewChatIn, x: Ctx = Depends(ctx)):
    """Talk to the draft snapshot (separate placement · separate experiment), with the caller's own token."""
    from backend.runtime_client import RuntimeError_, text_of_delta

    st = get_state()
    if not body.message.strip() and body.resume is None:
        raise Problem(400, "EMPTY_MESSAGE", "메시지를 입력하세요")
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행이 꺼져 있어 대화할 수 없습니다")
    cur = await _status(agent_id, x)
    if cur["state"] not in ("ready", "stale", "stale_syncing"):
        raise Problem(409, "PREVIEW_NOT_READY", "초안을 미리보기에 반영하는 중입니다", state=cur["state"],
                      job_run=cur.get("job_run"))
    if cur["state"] == "stale" and cur.get("error"):
        raise Problem(409, "PREVIEW_NOT_READY", "미리보기 준비가 끝나지 않았습니다", state=cur["state"])
    ref = cur["agent_ref"]
    session_id = body.session_id or f"pv-{uuid.uuid4()}"
    async with st.engine.begin() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
        await audit.record(conn, actor=x.email, action="agent.preview.chat", target_type="agent", target_id=str(a["id"]),
                           project_id=p["id"], detail={"session_id": session_id, "synced": cur["synced"]})

    async def gen():
        t0 = time.monotonic()
        trace_id, status, err = None, "completed", None
        last_msg_id = None
        started = False
        yield sse("turn", {"session_id": session_id, "agent_ref": ref, "synced": cur["synced"]})
        for attempt in range(2):  # a just-finished sync may not be in the runtime cache yet (30 s TTL)
            try:
                async for ev in st.runtime.stream(agent_ref=ref, message=body.message, session_id=session_id,
                                                  user_token=x.caller.user_token, channel="preview", resume=body.resume):
                    started = True
                    if ev.type == "delta":
                        text = text_of_delta(ev.data.get("content"))
                        if text:
                            mid = ev.data.get("id")
                            if mid and last_msg_id and mid != last_msg_id:
                                text = "\n\n" + text
                            last_msg_id = mid or last_msg_id
                            yield sse("delta", {"content": text})
                    elif ev.type == "interrupt":
                        yield sse("interrupt", {"id": ev.data.get("id"), "value": ev.data.get("value")})
                    elif ev.type == "trace":
                        trace_id = ev.data.get("trace_id")
                        status = ev.data.get("status") or status
                        yield sse("trace", {"trace_id": trace_id, "status": status})
                    elif ev.type == "error" or ev.data.get("error"):
                        e = ev.data.get("error") or ev.data
                        err = {"code": str(e.get("code", "RUNTIME_ERROR")), "message": str(e.get("message", ""))[:500]}
                        yield sse("error", err)
                break
            except RuntimeError_ as e:
                if not started and attempt == 0 and e.code in ("AGENT_NOT_PLACED", "RUNTIME_ERROR") and e.status in (404, 409):
                    await asyncio.sleep(8)
                    continue
                err = {"code": e.code, "message": str(e)}
                yield sse("error", err)
                break
            except Exception as e:  # noqa: BLE001
                err = {"code": "RUNTIME_ERROR", "message": f"{type(e).__name__}: {str(e)[:300]}"}
                yield sse("error", err)
                break
        yield sse("done", {"status": "failed" if err else status, "latency_ms": int((time.monotonic() - t0) * 1000),
                           "trace_id": trace_id, "session_id": session_id})

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ── 말로 만들기 · 말로 고치기 (project model service, caller identity) ─────────────────────────
DRAFT_SYSTEM = """당신은 사내 에이전트 설계를 돕는 도우미입니다. 사용자가 원하는 에이전트를 한국어로 설명하면
아래 JSON 한 개만 출력합니다(설명 · 코드블록 없이).
{"display_name": "사람이 읽는 이름(20자 이내)", "name": "영문 소문자-하이픈 이름(3~40자)",
 "description": "허브 카드에 보일 한 줄 소개", "instructions": "에이전트 지침(역할 · 답 형식 · 금지 사항, 5~10줄)",
 "skills": ["아래 스킬 목록의 ref 중 꼭 필요한 것만(최대 5개)"], "template_id": "아래 템플릿 id 중 하나",
 "example_questions": ["예시 질문 3개"], "needs": ["이 에이전트가 쓸 데이터 · 문서를 사람 말로(없으면 빈 목록)"]}
규칙: 목록에 없는 ref · id 를 만들지 않습니다. 지침에는 근거가 없으면 모른다고 답하라는 문장을 넣습니다."""

EDIT_SYSTEM = """당신은 사내 에이전트 지침 편집 도우미입니다. 현재 지침 · 스킬과 사용자의 수정 요청을 받으면
아래 JSON 한 개만 출력합니다(설명 · 코드블록 없이).
{"instructions": "수정 요청을 반영한 지침 전체", "add_skills": ["목록 ref 중 더할 것"], "remove_skills": ["뺄 ref"],
 "summary": "무엇을 바꿨는지 한 문장"}
규칙: 요청과 상관없는 문장은 그대로 둡니다. 목록에 없는 ref 를 만들지 않습니다."""


def parse_json_block(text: str) -> dict:
    t = (text or "").strip()
    m = re.search(r"\{.*\}", t, re.S)
    if not m:
        raise ValueError("no JSON object")
    return json.loads(m.group(0))


def slugify(s: str, fallback: str = "new-agent") -> str:
    v = re.sub(r"[^a-z0-9-]+", "-", (s or "").lower()).strip("-")
    v = re.sub(r"-{2,}", "-", v)[:40].strip("-")
    return v if len(v) >= 3 and v[0].isalpha() else fallback


def clean_draft(d: dict, skill_refs: set[str], template_ids: set[str], default_template: str) -> dict:
    skills = [s for s in (d.get("skills") or []) if isinstance(s, str) and s in skill_refs][:5]
    tpl = d.get("template_id") if d.get("template_id") in template_ids else default_template
    name = slugify(str(d.get("name") or ""), fallback=f"agent-{uuid.uuid4().hex[:6]}")
    return {"display_name": str(d.get("display_name") or "새 에이전트")[:40].strip(), "name": name,
            "description": str(d.get("description") or "").strip()[:200],
            "instructions": str(d.get("instructions") or "").strip()[:8000], "skills": skills, "template_id": tpl,
            "example_questions": [str(q)[:200] for q in (d.get("example_questions") or []) if q][:4],
            "needs": [str(n)[:120] for n in (d.get("needs") or []) if n][:5]}


async def _model_call(x: Ctx, project: dict, messages: list[dict], max_tokens: int = 3000) -> str:
    from backend.modules.skills import DBX  # project model service via Unity Gateway, caller token

    model = f"{get_state().settings.catalog}.{get_state().settings.project_schema(project['key'])}.llm"
    try:
        return await asyncio.to_thread(DBX.chat, x.caller.user_token, model, messages, max_tokens)
    except PermissionError as e:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다") from e
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "MODEL_CALL_FAILED", "과제 모델 서비스 호출에 실패했습니다 — 잠시 뒤 다시 시도하세요", str(e)[:300]) from e


async def _skill_menu(x: Ctx, project_key: str) -> list[dict]:
    from backend.modules.skills import build_library

    items = await build_library(x, project_key)
    return [i for i in items if i.get("in_uc") and i.get("status") in ("certified", "published")]


class DraftIn(BaseModel):
    project_key: str
    text: str = Field(min_length=4, max_length=4000)
    skills: list[str] = []  # 스킬로 만들기: chosen refs are kept as-is


@router.post("/agents/draft", operation_id="studio_agent_draft")
async def agent_draft(body: DraftIn, x: Ctx = Depends(ctx)):
    """문장 → Agent Spec 초안 재료(이름 · 지침 · 스킬 · 템플릿). The client creates it with POST /api/builder/agents."""
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, body.project_key)
        if p is None:
            raise not_found("과제")
        require_builder(x, p)
    skills = await _skill_menu(x, p["key"])
    refs = {s["ref"] for s in skills}
    tpls = {k: t for k, t in st.templates.items() if t.get("kind", "spec") == "spec"}  # 코드 · 옮긴 코드 틀은 빼고
    default_tpl = "business-data-assistant" if "business-data-assistant" in tpls else next(iter(tpls), "")
    menu = {"skills": [{"ref": s["ref"], "name": s["name"], "description": s["description"][:200]} for s in skills[:60]],
            "templates": [{"id": t["id"], "name": t.get("name"), "description": (t.get("description") or "")[:160]}
                          for t in tpls.values()]}
    msgs = [{"role": "system", "content": DRAFT_SYSTEM},
            {"role": "user", "content": "스킬 · 템플릿 목록:\n" + json.dumps(menu, ensure_ascii=False)},
            {"role": "user", "content": body.text + (f"\n\n반드시 쓸 스킬: {', '.join(body.skills)}" if body.skills else "")}]
    out = await _model_call(x, p, msgs)
    try:
        d = clean_draft(parse_json_block(out), refs, set(tpls), default_tpl)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DRAFT_PARSE_FAILED", "초안을 읽지 못했습니다 — 다시 시도하거나 템플릿으로 시작하세요", out[:300]) from e
    for s in body.skills:  # chosen skills stay even if the model dropped them
        if s in refs and s not in d["skills"]:
            d["skills"].append(s)
    return {"draft": d, "steps": ["할 일 이해", "지침 쓰기", "스킬 고르기", "지식 찾기"],
            "skill_names": {s["ref"]: s["name"] for s in skills}}


class NlEditIn(BaseModel):
    request: str = Field(min_length=2, max_length=2000)


@router.post("/agents/{agent_id}/nl-edit", operation_id="studio_nl_edit")
async def nl_edit(agent_id: str, body: NlEditIn, x: Ctx = Depends(ctx)):
    """"말로 고치기" → 변경 제안(전 · 후). Nothing is saved; the builder applies it with PUT …/form."""
    st = get_state()
    async with st.engine.connect() as conn:
        a, p = await _agent_for_builder(conn, x, agent_id)
    s = (a.get("draft_spec") or {}).get("spec") or {}
    before = {"instructions": ((s.get("instructions") or {}).get("text") or ""),
              "skills": [sk.get("ref") for sk in s.get("skills") or []]}
    skills = await _skill_menu(x, p["key"])
    refs = {k["ref"] for k in skills}
    msgs = [{"role": "system", "content": EDIT_SYSTEM},
            {"role": "user", "content": json.dumps({"current": before, "skill_list": [{"ref": k["ref"], "name": k["name"]} for k in skills[:60]]}, ensure_ascii=False)},
            {"role": "user", "content": body.request}]
    out = await _model_call(x, p, msgs)
    try:
        d = parse_json_block(out)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "DRAFT_PARSE_FAILED", "제안을 읽지 못했습니다 — 다시 시도하세요", out[:300]) from e
    after_skills = [r for r in before["skills"] if r not in set(d.get("remove_skills") or [])]
    after_skills += [r for r in d.get("add_skills") or [] if r in refs and r not in after_skills]
    after = {"instructions": str(d.get("instructions") or before["instructions"]).strip()[:20000], "skills": after_skills}
    return {"before": before, "after": after, "summary": str(d.get("summary") or "")[:300]}


def can_build(x: Ctx, project: dict) -> bool:
    return bool(project_roles(x, project) & {"owners", "developers", "admin"})


# ── AI 로 채우기 · 예시로 채우기 (구성 화면 · 구성 탭, T190C2) ─────────────────────────────────────────
FILL_SYSTEM = {
    "instructions": """당신은 사내 에이전트 지침을 쓰는 도우미입니다. 주어진 에이전트 정보로 지침을 한국어로 씁니다.
아래 JSON 한 개만 출력합니다(설명 · 코드블록 없이). {"text": "지침 5~10줄 — 역할 · 근거 · 답 형식 · 하지 말 것"}
규칙: 근거가 없으면 추측하지 말고 모른다고 답하라는 줄을 넣습니다. 지금 지침이 있으면 그 뜻을 살려 다듬습니다.""",
    "intro": """당신은 사내 에이전트 허브 카드의 소개를 쓰는 도우미입니다. 주어진 정보로 쓰는 사람이 읽을 소개를 씁니다.
아래 JSON 한 개만 출력합니다. {"text": "누가 무엇을 물으면 무엇을 근거로 어떻게 답하는지 한두 문장(120자 이내)"}""",
    "questions": """당신은 사내 에이전트의 예시 질문을 만드는 도우미입니다. 쓰는 사람이 실제로 물을 법한 질문을 만듭니다.
아래 JSON 한 개만 출력합니다. {"questions": ["질문 1", "질문 2", "질문 3"]}
규칙: 붙인 데이터 · 문서 범위 안의 질문만, 한 질문 60자 이내.""",
    "examples": """당신은 사내 에이전트 템플릿의 업무 예시를 만드는 도우미입니다. 주어진 템플릿(하는 일)과 과제(업무 영역)에
맞는 업무 사례 3개를 만듭니다. 아래 JSON 한 개만 출력합니다.
{"examples": [{"name": "에이전트 이름(20자 이내)", "area": "업무 영역 한 낱말", "instructions": "지침 4~8줄",
               "questions": ["시험 질문 3개"]}]}
규칙: 과제 이름 · 설명에 맞는 업무를 고릅니다. 지침에는 근거가 없으면 추측하지 말라는 줄을 넣습니다.""",
}


class FillIn(BaseModel):
    project_key: str
    field: str = Field(pattern="^(instructions|intro|questions|examples)$")
    name: str = Field(default="", max_length=120)
    instructions: str = Field(default="", max_length=8000)
    template: str = Field(default="", max_length=400, description="템플릿 이름 · 하는 일")
    data: list[str] = Field(default=[], max_length=20, description="붙인 데이터 · 문서 이름")
    tools: list[str] = Field(default=[], max_length=20)
    skills: list[str] = Field(default=[], max_length=20)


def fill_prompt(body: FillIn, project: dict) -> list[dict]:
    info = {"과제": project.get("name") or project["key"], "과제 설명": (project.get("description") or "")[:300],
            "템플릿": body.template, "이름": body.name, "지금 지침": body.instructions[:3000],
            "붙인 데이터 · 문서": body.data, "도구": body.tools, "스킬": body.skills}
    return [{"role": "system", "content": FILL_SYSTEM[body.field]},
            {"role": "user", "content": json.dumps({k: v for k, v in info.items() if v}, ensure_ascii=False)}]


def clean_fill(field: str, d: dict) -> dict:
    if field in ("instructions", "intro"):
        text = str(d.get("text") or "").strip()
        if not text:
            raise ValueError("empty")
        return {"text": text[:8000 if field == "instructions" else 300]}
    if field == "questions":
        qs = [str(q).strip()[:200] for q in (d.get("questions") or []) if str(q).strip()][:5]
        if not qs:
            raise ValueError("empty")
        return {"questions": qs}
    exs = []
    for e in (d.get("examples") or [])[:4]:
        if not isinstance(e, dict) or not e.get("name") or not e.get("instructions"):
            continue
        exs.append({"name": str(e["name"]).strip()[:40], "area": str(e.get("area") or "").strip()[:20],
                    "instructions": str(e["instructions"]).strip()[:4000],
                    "questions": [str(q).strip()[:200] for q in (e.get("questions") or []) if str(q).strip()][:5]})
    if not exs:
        raise ValueError("empty")
    return {"examples": exs}


@router.post("/fill", operation_id="studio_fill")
async def fill(body: FillIn, x: Ctx = Depends(ctx)):
    """'AI 로 채우기'(지침 · 소개 · 예시 질문) · '예시로 채우기'(템플릿 × 과제 업무 사례 3개) — 과제 모델 서비스를
    요청자 권한으로 부름(과제 비용 · 한도 · 가드레일 그대로). 저장하지 않음 — 화면이 받아서 넣는다."""
    st = get_state()
    async with st.engine.connect() as conn:
        p = await repo.get_project(conn, body.project_key)
    if p is None:
        raise not_found("과제")
    require_builder(x, p)
    out = await _model_call(x, p, fill_prompt(body, p), max_tokens=2500)
    try:
        return clean_fill(body.field, parse_json_block(out)) | {"field": body.field}
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "FILL_PARSE_FAILED", "AI 초안을 읽지 못했습니다 — 다시 시도하세요", out[:300]) from e
