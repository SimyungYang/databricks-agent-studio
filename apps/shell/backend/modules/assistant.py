"""/api/assistant — Agent Studio 도우미 (홈 질문 창 + 머리글 도우미 = 같은 대화). T190I.

근거: 설계 결정 '홈 도우미' · docs/home-assistant-path.md (안 C). 질문 종류별로 길을 나눈다 — 모두 묻는 사람 권한:

| 길 (route) | 질문 | 원본 |
|---|---|---|
| asset  | 에이전트 · 스킬 · 작업함(승인 · 내 요청) · 과제 예산 · 표 · 볼륨 | 앱 메타(Lakebase) · 작업함 · 시스템 표 · UC information_schema (OBO SQL) |
| hub    | 업무 (규정 · IT · 인사 …) | 허브 공식 에이전트로 넘김 (그 에이전트 대화를 질문을 넣은 채 엶) |
| disc   | 대시보드 · Genie 에이전트 찾기 | Genie One Discover 링크 (재구현 안 함) |
| genie  | 그 밖의 데이터 · 지식 질문 | Genie One MCP ``system.ai.genie_one_mcp`` (셸 ``ai-gateway`` 범위) — ask 뒤 화면이 poll |

앱 자산 질문은 Genie 를 거치지 않는다(빠름). 앱 메타를 UC 표 · Pages 로 Genie One 에 넣지 않는다.
대화 기록 = 화면(사용자별 브라우저 저장) + 턴마다 MLflow 트레이스(사용자별 도우미 실험, best effort).

Genie One 하루 한도 (T190I2 · 설계 결정 "사용자별 하루 한도 = T175D 규칙 표 기본값"): 한도 값은 관리 › 기본값 게시본
(``/api/policy/defaults`` 의 ``ai_genie_per_user_day``, 없으면 50 — 규칙 표의 '앱이 세는 사용자당 하루' 기본값). 쓴 횟수 =
오늘(한국 시간) 이 사람의 ``core.audit_events`` ``assistant.genie_ask`` 행 수. 넘으면 Genie One 을 부르지 않고 안내만.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import Problem
from backend.state import get_state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/assistant", tags=["assistant"])

GENIE_MCP = "system.ai.genie_one_mcp"
ROUTE_LABEL = {"asset": "앱 자산에서 찾음", "genie": "Genie One 에 물음", "hub": "허브 에이전트로 넘김",
               "disc": "Discover 로 안내"}
ROUTE_SCOPE = {"asset": "내 권한 범위", "genie": "사용자 권한", "hub": "", "disc": ""}

# ═══════════════════════════════════════════════════════════════════════════════
# 질문 나누기 (pure — unit-tested)
# ═══════════════════════════════════════════════════════════════════════════════
_TAIL = re.compile(r"(이|가|은|는|을|를|에|의|로|으로|도|요|나요|해 줘|해줘|줘|알려|주세요|어떻게|되나요|있어|있나|뭐야|에서|하는|관련)$")
_STOP = {"에이전트", "있어", "있나", "처리", "찾아", "알려", "어디", "뭐야", "누가", "스킬", "쓰는", "얼마", "남았어",
         "과제", "예산", "비용", "테이블", "볼륨", "어느", "찾기", "보여", "무슨", "어떤", "내가", "우리"}
HUB_Q = re.compile(r"VPN|vpn|비밀번호|노트북|프린터|메일 용량|휴가|연차|반차|경조|재택|복리후생|규정|계약서|영수증|전표|출장|일비|수당|"
                   r"인사|급여|보안 점검|계정 잠|와이파이|Wi-?Fi|모니터|헬프데스크")
DISC_Q = re.compile(r"대시보드|dashboard|Genie 에이전트|Genie 공간|지니 에이전트|지니 공간", re.I)
INBOX_KIND_Q = [(re.compile(r"과제 등록|등록 신청"), "project_register"), (re.compile(r"커넥터"), "connector_request"),
                (re.compile(r"게시 승인"), "publish"), (re.compile(r"접근 요청"), "access_request"),
                (re.compile(r"스킬 인증"), "skill_review")]


def words(q: str) -> list[str]:
    """질문 → 찾을 낱말 (조사 · 흔한 말 뺌, 2글자 이상)."""
    out = []
    for w in re.sub(r"[?!.,\"'—·()\[\]]", " ", q).split():
        w = _TAIL.sub("", w)
        w = _TAIL.sub("", w)
        if len(w) >= 2 and w not in _STOP:
            out.append(w.lower())
    return out


def classify(q: str) -> tuple[str, str]:
    """(route, intent). route = asset · hub · disc · genie. 규칙 순서는 목업 hlpAnswer 와 같다."""
    if DISC_Q.search(q):
        return "disc", "discover"
    if re.search(r"내 요청|보낸 요청|요청한 것", q):
        return "asset", "mine"
    for rx, kind in INBOX_KIND_Q:
        if rx.search(q):
            return "asset", f"inbox:{kind}"
    if "예산" in q and re.search(r"막힌|막힘|막혔|넘은|초과", q):
        return "asset", "budget_blocked"
    if re.search(r"승인할|확인할 일|처리할 것|처리할 일|작업함|기다리는 일|할 일", q):
        return "asset", "todo"
    if re.search(r"예산|비용", q):
        return "asset", "budget"
    if "스킬" in q:
        return "asset", "skill"
    if re.search(r"테이블|볼륨|어느 표|표 어디|표 찾|무슨 표|데이터셋", q):
        return "asset", "table"
    if "에이전트" in q:
        return "asset", "agent"
    if HUB_Q.search(q):
        return "hub", "hub"
    return "genie", "genie"


def score(text: str, ws: list[str]) -> int:
    t = (text or "").lower()
    return sum(2 if w in t else (1 if len(w) >= 3 and w[:2] in t else 0) for w in ws)


def ranked(items: list[dict], ws: list[str], text_of) -> list[dict]:
    sc = [(score(text_of(i), ws), i) for i in items]
    return [i for s, i in sorted((p for p in sc if p[0] > 0), key=lambda p: -p[0])]


_LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")


def genie_answer(final: str | None, deep_link: str | None) -> tuple[str, list[dict]]:
    """Genie One final_answer(markdown) → (본문, 근거 링크). 링크는 근거 줄로 빼고 본문엔 글자만 남긴다."""
    text = final or ""
    sources, seen = [], set()
    for label, href in _LINK.findall(text):
        if href in seen:
            continue
        seen.add(href)
        sources.append({"label": "질의 결과" if label.lower() == "query result" else label, "href": href})
    text = _LINK.sub(lambda m: "" if m.group(1).lower() in ("query result", "explore in databricks") else m.group(1), text)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", text)).strip()
    if deep_link and deep_link not in seen:
        sources.append({"label": "Genie One 대화", "href": deep_link})
    return text, sources


def answer(route: str, text: str, *, cards: list[dict] | None = None, actions: list[dict] | None = None,
           sources: list[dict] | None = None, **extra) -> dict:
    return {"route": route, "path_label": ROUTE_LABEL[route], "scope_label": ROUTE_SCOPE[route], "text": text,
            "cards": cards or [], "actions": actions or [], "sources": sources or [], **extra}


def card(kind: str, name: str, sub: str = "", to: str | None = None, href: str | None = None) -> dict:
    return {"kind": kind, "name": name, "sub": sub, "to": to, "href": href}


def usd(v: float | None) -> str:
    return "—" if v is None else f"US${v:,.2f}"


def examples_for(*, is_admin: bool, owns: bool, project_names: list[str]) -> list[str]:
    """추천 질문 = 역할 · 내 과제 (목업 HLP_EX_OF 규칙, 과제 이름은 실제 과제)."""
    p = project_names[0] if project_names else None
    budget = f"{pj_name(p)} 과제 예산 얼마 남았어?" if p else "우리 과제 예산 얼마 남았어?"
    if is_admin:
        return ["과제 등록 신청 들어온 것", "예산 막힌 곳 있어?", "커넥터 요청 기다리는 것", "내가 승인할 것", budget,
                "게시 승인 기다리는 것"]
    if owns:
        return ["경비 처리 에이전트 있어?", "내가 승인할 것", budget, "지난달 채널별 매출", "VPN 이 자꾸 끊겨요",
                "매출 대시보드 찾아 줘"]
    return ["쓸 수 있는 에이전트 있어?", "내가 보낸 요청은?", budget, "VPN 이 자꾸 끊겨요", "연차 며칠 남았어?",
            "매출 대시보드 찾아 줘"]


# ═══════════════════════════════════════════════════════════════════════════════
# Genie One 하루 한도 (pure 부분 — unit-tested)
# ═══════════════════════════════════════════════════════════════════════════════
GENIE_DAY_KEY = "ai_genie_per_user_day"
GENIE_DAY_DEFAULT = 50
GENIE_AUDIT = "assistant.genie_ask"
KST = timezone(timedelta(hours=9))


def day_start_utc(now: datetime | None = None) -> datetime:
    """오늘 00:00 (한국 시간) 을 UTC 로 — 한도는 이때 다시 찬다."""
    n = (now or datetime.now(timezone.utc)).astimezone(KST)
    return n.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def genie_limit_of(defaults: dict | None) -> int:
    """관리 › 기본값 게시본의 값 (양의 정수만), 없거나 틀리면 기본 50."""
    v = (defaults or {}).get(GENIE_DAY_KEY)
    try:
        n = int(v)
    except (TypeError, ValueError):
        return GENIE_DAY_DEFAULT
    return n if n > 0 else GENIE_DAY_DEFAULT


def quota_view(used: int, limit: int) -> dict:
    return {"used": used, "limit": limit, "left": max(0, limit - used), "over": used >= limit,
            "label": f"오늘 Genie One 질문 {used} / {limit}회", "resets": "내일 00:00 (한국 시간)"}


def over_limit_answer(q: dict) -> dict:
    return answer("genie", f"오늘 Genie One 질문 한도(하루 {q['limit']}회)를 다 썼습니다. {q['resets']}에 다시 물을 수 있습니다.\n"
                           "에이전트 · 스킬 · 과제 · 승인 같은 앱 질문과 허브 에이전트로 넘기는 질문은 계속 답합니다.",
                  actions=[{"label": "허브에서 에이전트 찾기", "to": "/hub"}], quota=q, limited=True)


async def genie_limit() -> int:
    try:
        from backend.modules.admin import current_defaults

        return genie_limit_of(await current_defaults())
    except Exception as e:  # noqa: BLE001 — 관리 기본값을 못 읽어도 기본 한도로
        log.info("assistant genie limit default: %s", type(e).__name__)
        return GENIE_DAY_DEFAULT


async def genie_used(email: str) -> int:
    from sqlalchemy import func, select

    from platform_core.schema import audit_events as T

    q = select(func.count()).select_from(T).where(T.c.actor == email, T.c.action == GENIE_AUDIT,
                                                   T.c.at >= day_start_utc())
    async with get_state().engine.connect() as conn:
        return int((await conn.execute(q)).scalar() or 0)


async def genie_quota(email: str) -> dict:
    limit, used = await asyncio.gather(genie_limit(), genie_used(email))
    return quota_view(used, limit)


async def genie_count(x: Ctx, ids: dict, where: str | None) -> None:
    from platform_core import audit

    async with get_state().engine.begin() as conn:
        await audit.record(conn, actor=x.email, action=GENIE_AUDIT, target_type="genie_one",
                           target_id=ids.get("conversation_id") or "", detail={"where": (where or "")[:80]})


# ═══════════════════════════════════════════════════════════════════════════════
# 도우미 = 허브 공식 에이전트 (리드 결정 2026-12-16 — 과제 '플랫폼 운영' platform-ops 의 studio-helper)
#   id 는 env ``AS_ASSISTANT_AGENT_ID`` 가 있으면 그것, 없으면 과제 키 · 에이전트 이름으로 앱 메타에서 찾음 (배포본 ·
#   dev-slice 가 서로 다른 id 를 가져도 env 없이 맞음). 창의 "허브 공식 에이전트" 링크는 공식 행이 살아 있을 때만.
# ═══════════════════════════════════════════════════════════════════════════════
HELPER_PROJECT = os.environ.get("AS_ASSISTANT_PROJECT", "platform-ops")
HELPER_NAME = os.environ.get("AS_ASSISTANT_AGENT_NAME", "studio-helper")
_HELPER: dict[str, Any] = {"at": 0.0, "v": None}
HELPER_TTL_S = 300


async def helper_agent() -> dict | None:
    """``{id, official}`` 또는 None (등록 전). 5분 캐시 — 홈 · 창이 열릴 때마다 표를 읽지 않게."""
    if time.monotonic() - _HELPER["at"] < HELPER_TTL_S:
        return _HELPER["v"]
    v = None
    try:
        from sqlalchemy import select

        from platform_core.schema import agents as TA
        from platform_core.schema import projects as TP

        env = os.environ.get("AS_ASSISTANT_AGENT_ID") or ""
        async with get_state().engine.connect() as conn:
            if env:
                q = select(TA.c.id).where(TA.c.id == env)
            else:
                q = (select(TA.c.id).join(TP, TP.c.id == TA.c.project_id)
                     .where(TP.c.key == HELPER_PROJECT, TA.c.name == HELPER_NAME))
            row = (await conn.execute(q)).first()
            if row is not None:
                from backend.modules.hub_access import official_map

                aid = str(row.id)
                v = {"id": aid, "official": aid in await official_map(conn)}
    except Exception as e:  # noqa: BLE001 — 표 · 모듈이 없으면 등록 전과 같음
        log.info("assistant helper lookup: %s", type(e).__name__)
    _HELPER.update(at=time.monotonic(), v=v)
    return v


# ═══════════════════════════════════════════════════════════════════════════════
# 원본 읽기 (adapters — 다른 모듈의 함수를 그대로 부름, 권한 판정 포함)
# ═══════════════════════════════════════════════════════════════════════════════
def _host() -> str:
    from backend.modules.skills import _host as h

    return h()


def _token(x: Ctx) -> str:
    if not x.caller.user_token:
        raise Problem(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
    return x.caller.user_token


async def _inbox(x: Ctx) -> dict:
    from backend.modules.inbox import collect

    return await collect(x)


async def _visible_projects(x: Ctx) -> list[dict]:
    async with get_state().engine.connect() as conn:
        ps = await repo.list_projects(conn)
    return [p for p in ps if x.is_admin or project_roles(x, p)]


def _can_cost(x: Ctx, p: dict) -> bool:
    return x.is_admin or bool(project_roles(x, p) & {"owners", "developers"})


async def _costs(x: Ctx, key: str) -> dict:
    from backend.modules.console import project_costs

    return await project_costs(key, 30, x)


async def _agents_visible(x: Ctx) -> list[dict]:
    """볼 수 있는 에이전트 = 게시된 것(허브 · 공식 · 과제 공개) + 내가 만드는 과제의 초안. 같은 id 는 한 번."""
    from backend.modules.builder import list_agents
    from backend.modules.hub_access import cards

    pub, mine = await asyncio.gather(cards(None, x, scope="all"), list_agents(None, x), return_exceptions=True)
    out: dict[str, dict] = {}
    for c in [] if isinstance(pub, BaseException) else pub["items"]:
        if c.get("source") == "internal":
            out[c["id"]] = {"id": c["id"], "name": c["display_name"], "desc": c.get("description") or "",
                            "project": c.get("project_name") or c.get("project_key"), "official": bool(c.get("official")),
                            "access": c.get("access"), "users": c.get("users") or 0, "hub": True,
                            "examples": " ".join(c.get("example_questions") or [])}
    for a in [] if isinstance(mine, BaseException) else mine["items"]:
        aid = str(a["id"])
        if aid not in out:
            out[aid] = {"id": aid, "name": a["display_name"], "desc": a.get("description") or "",
                        "project": a.get("project_key"), "official": False, "access": "ok", "users": 0, "hub": False,
                        "examples": "", "status": a.get("hub_status")}
    return list(out.values())


def _agent_card(a: dict) -> dict:
    st = "허브 공식" if a["official"] else ("게시됨" if a["hub"] else "초안")
    return card("에이전트", a["name"], f"{a['project']} · {st}", to=f"/hub/{a['id']}" if a["hub"] else f"/agents/{a['id']}")


async def _skills_visible(x: Ctx) -> list[dict]:
    st = get_state()
    items = [{"ref": s["ref"], "name": s["name"], "desc": s.get("description") or "", "scope": "표준",
              "to": f"/skills/std/{s['name']}"} for s in st.skills_catalog]
    try:
        from platform_core.schema import skills as T_SKILLS
        from sqlalchemy import select

        async with st.engine.connect() as conn:
            rows = repo.rows((await conn.execute(select(T_SKILLS))).all())
            ps = {p["id"]: p for p in await repo.list_projects(conn)}
        for r in rows:
            p = ps.get(r.get("project_id"))
            if r["scope"] != "standard" and p is not None and not (x.is_admin or project_roles(x, p)):
                continue
            if any(i["ref"] == r["uc_name"] for i in items):
                continue
            items.append({"ref": r["uc_name"], "name": r["uc_name"].split(".")[-1], "desc": r.get("description") or "",
                          "scope": p["name"] if p else "표준", "to": f"/skills/{r['id']}"})
    except Exception as e:  # noqa: BLE001
        log.info("skills table read failed: %s", type(e).__name__)
    return items


async def _agents_using(x: Ctx, ref: str) -> list[dict]:
    """스킬을 붙인 에이전트 (게시본 spec · 내 초안 spec) — 볼 수 있는 것만."""
    from backend.modules.hub_access import cards

    st = get_state()
    async with st.engine.connect() as conn:
        pub = await repo.published_agents_any(conn, [st.settings.runtime_id])
    seen = {c["id"] for c in (await cards(None, x, scope="all"))["items"]}
    vis = await _agents_visible(x)
    by_id = {a["id"]: a for a in vis}

    def refs(spec: dict | None) -> set[str]:
        s = (spec or {}).get("spec") or {}
        sk = s.get("skills") or []
        if isinstance(sk, dict):
            sk = sk.get("pinned") or []
        return {k.get("ref") for k in sk if isinstance(k, dict)}

    out = [by_id[str(a["id"])] for a in pub if str(a["id"]) in seen and str(a["id"]) in by_id and ref in refs(a.get("spec"))]
    async with st.engine.connect() as conn:
        for a in vis:
            if a["hub"] or any(o["id"] == a["id"] for o in out):
                continue
            row = await repo.get_agent(conn, a["id"])
            if row and ref in refs(row.get("draft_spec")):
                out.append(a)
    return out


UC_SQL = """
  SELECT * FROM (
    SELECT table_catalog AS c, table_schema AS s, table_name AS n, table_type AS kind, comment
      FROM system.information_schema.tables
     WHERE table_catalog NOT IN ('system', '__databricks_internal') AND table_schema <> 'information_schema'
       AND (lower(table_name) LIKE :p OR lower(coalesce(comment, '')) LIKE :p)
     LIMIT 8)
  UNION ALL SELECT * FROM (
    SELECT volume_catalog, volume_schema, volume_name, 'VOLUME', comment
      FROM system.information_schema.volumes
     WHERE volume_catalog NOT IN ('system', '__databricks_internal')
       AND (lower(volume_name) LIKE :p OR lower(coalesce(comment, '')) LIKE :p)
     LIMIT 4)"""

KIND_LABEL = {"MANAGED": "표", "EXTERNAL": "표", "VIEW": "뷰", "MATERIALIZED_VIEW": "구체화 뷰", "STREAMING_TABLE": "스트리밍 표",
              "METRIC_VIEW": "메트릭 뷰", "FOREIGN": "외부 표", "VOLUME": "볼륨"}


async def _uc_find(x: Ctx, ws: list[str]) -> list[dict]:
    from backend.modules.ops import _run_sql
    from platform_core.identity import user_client_from

    _token(x)
    w = user_client_from(x.caller)
    wh = get_state().settings.warehouse_id
    out, seen = [], set()
    for word in ws[:2] or [""]:
        rows = await asyncio.to_thread(_run_sql, w, wh, UC_SQL, [{"name": "p", "value": f"%{word}%"}], 60)
        for r in rows:
            fq = f"{r['c']}.{r['s']}.{r['n']}"
            if fq not in seen:
                seen.add(fq)
                out.append(r | {"fq": fq})
    return out


# ═══════════════════════════════════════════════════════════════════════════════
# 길마다 답
# ═══════════════════════════════════════════════════════════════════════════════
def _inbox_cards(items: list[dict]) -> list[dict]:
    return [card(i.get("kind_label") or i["kind"], i["title"],
                 " · ".join(s for s in [(i.get("project") or {}).get("name"), i.get("sub"), i.get("status_label")] if s),
                 to=i.get("to") or "/inbox") for i in items[:4]]


async def ans_mine(x: Ctx) -> dict:
    mine = (await _inbox(x))["mine"]
    return answer("asset", f"내 요청 {len(mine)}건입니다." if mine else "보낸 요청이 없습니다.", cards=_inbox_cards(mine),
                  actions=[{"label": "작업함 열기", "to": "/inbox?tab=mine"}])


async def ans_todo(x: Ctx, kind: str | None = None) -> dict:
    box = await _inbox(x)
    todo = [i for i in box["todo"] if kind is None or i["kind"] == kind]
    if kind:
        label = next((k["label"] for k in box.get("kinds", []) if k["kind"] == kind), kind)
        text = f"{label} {len(todo)}건이 기다립니다." if todo else f"{label} 기다리는 것이 없습니다."
    else:
        by: dict[str, int] = {}
        for i in todo:
            by[i.get("kind_label") or i["kind"]] = by.get(i.get("kind_label") or i["kind"], 0) + 1
        text = (f"처리할 것 {len(todo)}건입니다. " + " · ".join(f"{k} {n}건" for k, n in by.items())) if todo else "처리할 것이 없습니다."
    return answer("asset", text.strip(), cards=_inbox_cards(todo), actions=[{"label": "작업함 열기", "to": "/inbox"}])


_GENERIC = {"과제", "프로젝트", "팀", "업무", "시험", "테스트"}


def pj_name(name: str) -> str:
    """'영업 과제' → '영업' (답 문장에 '과제 과제'가 겹치지 않게)."""
    return re.sub(r"\s*과제$", "", name).strip() or name


def _match_project(ps: list[dict], q: str) -> dict | None:
    """질문에 든 과제 — 전체 이름(3점) · 키(2점) · 이름 낱말(1점, '과제' 같은 흔한 말 뺌). 가장 높은 것."""
    ql = q.lower()

    def sc(p: dict) -> int:
        nm = pj_name(p["name"]).lower()
        if nm in ql:
            return 3
        if re.search(rf"(?<![a-z0-9-]){re.escape(p['key'].lower())}(?![a-z0-9-])", ql):
            return 2
        return int(any(len(w) >= 2 and w.lower() not in _GENERIC and w.lower() in ql for w in re.split(r"[ ·]+", p["name"])))

    best = max(ps, key=sc, default=None)
    return best if best is not None and sc(best) > 0 else None


def budget_text(name: str, c: dict) -> str:
    b = c.get("budget") or {}
    mtd = c.get("month_to_date_usd") or 0.0
    lim = b.get("monthly_usd")
    if not lim:
        return f"{pj_name(name)} 과제는 아직 예산이 없습니다. 이번 달 사용 {usd(mtd)} 입니다."
    left = max(0.0, float(lim) - float(mtd))
    pct = b.get("used_pct") if b.get("used_pct") is not None else round(mtd * 100 / float(lim), 1)
    tail = "" if b.get("applied", True) else " (예산은 신청됨 — 아직 계정에 반영 전)"
    return f"{pj_name(name)} 과제 이번 달 예산 {usd(float(lim))} 중 {usd(left)} 남았습니다 ({pct}% 사용).{tail}"


async def ans_budget(x: Ctx, q: str) -> dict:
    allp = await _visible_projects(x)
    async with get_state().engine.connect() as conn:
        everyone = await repo.list_projects(conn)
    p = _match_project(everyone, q)
    mine = [p2 for p2 in allp if _can_cost(x, p2) and p2["status"] == "active"]
    if p is None and len(mine) == 1:
        p = mine[0]
    if p is None:
        return answer("asset", "어느 과제인지 골라 주세요.",
                      cards=[card("과제", m["name"], f"과제 오너 {m['owner_email']}", to=f"/projects/{m['key']}/cost") for m in mine[:4]])
    if not _can_cost(x, p):
        return answer("asset", f"{pj_name(p['name'])} 과제 예산은 과제 오너 · 구성원만 봅니다. 과제 오너는 {p['owner_email']} 님입니다.")
    try:
        c = await _costs(x, p["key"])
    except Problem as e:
        return answer("asset", f"{pj_name(p['name'])} 과제 비용을 읽지 못했습니다 — {e.title}",
                      cards=[card("과제", p["name"], "비용 · 예산", to=f"/projects/{p['key']}/cost")])
    b = c.get("budget") or {}
    sub = " · ".join(s for s in [f"과제 오너 {p['owner_email']}", usd(b.get("monthly_usd")) if b.get("monthly_usd") else None,
                                 f"{b['used_pct']}%" if b.get("used_pct") is not None else None] if s)
    return answer("asset", budget_text(p["name"], c), cards=[card("과제", p["name"], sub, to=f"/projects/{p['key']}/cost")],
                  sources=[{"label": s} for s in c.get("sources", [])[:3]])


async def ans_budget_blocked(x: Ctx) -> dict:
    ps = [p for p in await _visible_projects(x) if _can_cost(x, p) and p["status"] == "active"][:10]
    res = await asyncio.gather(*(_costs(x, p["key"]) for p in ps), return_exceptions=True)
    hit, failed = [], 0
    for p, c in zip(ps, res):
        if isinstance(c, BaseException):
            failed += 1
            log.info("budget read failed for %s: %s", p["key"], type(c).__name__)
            continue
        b = c.get("budget") or {}
        if b.get("used_pct") is not None and b["used_pct"] >= 100:
            hit.append(card("예산", p["name"], f"{usd(c.get('month_to_date_usd'))} · {b['used_pct']}% · 예산 막힘",
                            to=f"/admin/cost/{p['key']}" if x.is_admin else f"/projects/{p['key']}/cost"))
    text = (f"예산으로 막힌 곳 {len(hit)}개입니다." if hit else
            "과제 예산을 읽지 못했습니다 — 시스템 표 조회 권한을 확인하세요." if ps and failed == len(ps) else
            "예산으로 막힌 곳이 없습니다 — 내가 볼 수 있는 과제 기준.")
    if failed and hit or (failed and failed < len(ps)):
        text += f" ({failed}개 과제는 읽지 못함)"
    return answer("asset", text,
                  cards=hit[:4], sources=[{"label": "system.billing.usage"}, {"label": "계정 예산"}])


async def ans_skill(x: Ctx, q: str) -> dict:
    ws = words(q)
    sk = await _skills_visible(x)
    hit = ranked(sk, ws, lambda s: f"{s['name']} {s['desc']}")
    if not hit:
        return answer("asset", "볼 수 있는 스킬 중 맞는 것이 없습니다.", actions=[{"label": "스킬 보기", "to": "/skills"}])
    s = hit[0]
    users = await _agents_using(x, s["ref"])
    return answer("asset", f"{s['name']} 스킬을 쓰는 에이전트 — 내가 볼 수 있는 것 {len(users)}개입니다.",
                  cards=[card("스킬", s["name"], f"{s['scope']} · {s['ref']}", to=s["to"])]
                  + [_agent_card(a) for a in users[:4]])


async def ans_table(x: Ctx, q: str) -> dict:
    rows = await _uc_find(x, words(q))
    host = _host()
    cards_ = [card(KIND_LABEL.get(str(r["kind"]).upper(), "표"), r["fq"], (r.get("comment") or "")[:80],
                   href=f"{host}/explore/data/{r['c']}/{r['s']}/{r['n']}" if str(r["kind"]).upper() != "VOLUME"
                   else f"{host}/explore/data/volumes/{r['c']}/{r['s']}/{r['n']}") for r in rows[:4]]
    return answer("asset", f"내 권한으로 보이는 것 {len(rows)}개입니다 — UC information_schema." if rows
                  else "내 권한으로 보이는 것 중 맞는 것이 없습니다.", cards=cards_,
                  actions=[{"label": "데이터 · 지식에서 찾기", "to": "/knowledge/find"}],
                  sources=[{"label": "system.information_schema"}])


async def ans_agent(x: Ctx, q: str) -> dict:
    ws = words(q)
    ags = await _agents_visible(x)
    hit = ranked(ags, ws, lambda a: f"{a['name']} {a['desc']} {a['examples']}") if ws else \
        sorted([a for a in ags if a["access"] == "ok"], key=lambda a: -a["users"])
    if not hit:
        return answer("asset", "볼 수 있는 에이전트 중 맞는 것이 없습니다.",
                      actions=[{"label": "허브에서 찾기", "to": "/hub"}, {"label": "새 에이전트 만들기", "to": "/create"}])
    return answer("asset", f"볼 수 있는 에이전트 중 맞는 것 {len(hit)}개입니다.", cards=[_agent_card(a) for a in hit[:4]],
                  actions=[{"label": "허브에서 더 찾기", "to": "/hub"}])


async def best_official(x: Ctx, q: str) -> dict | None:
    """업무 질문 → 맞는 허브 공식 에이전트 (설명 · 예시 질문 낱말 점수, 도우미 자신은 뺌)."""
    from backend.modules.hub_access import cards

    me = (await helper_agent() or {}).get("id") or ""
    items = [c for c in (await cards(None, x, scope="official"))["items"] if c["id"] != me and c.get("source") == "internal"]
    hit = ranked(items, words(q), lambda c: f"{c['display_name']} {c.get('description') or ''} {c.get('category') or ''} "
                                            f"{' '.join(c.get('example_questions') or [])}")
    return hit[0] if hit else None


def ans_disc() -> dict:
    return answer("disc", "대시보드 · Genie 에이전트는 Databricks Discover 에서 나에게 공유된 것을 찾습니다.",
                  actions=[{"label": "Discover 에서 찾기 ↗", "href": f"{_host()}/one"}])


async def genie_ask(x: Ctx, q: str, conversation_id: str | None) -> dict:
    from backend.modules.playground import GW

    url = f"{_host()}/ai-gateway/mcp-services/{GENIE_MCP}"
    args: dict[str, Any] = {"question": q}
    if conversation_id:
        args["conversation_id"] = conversation_id
    r = await GW.mcp_call(_token(x), url, "genie_ask", args, timeout=60)
    sc = r.get("structuredContent") or {}
    if r.get("isError") or not sc.get("response_id"):
        txt = " ".join(c.get("text", "") for c in r.get("content") or [] if isinstance(c, dict))[:300]
        raise Problem(502, "GENIE_ASK_FAILED", "Genie One 에 묻지 못했습니다", txt)
    return {"conversation_id": sc["conversation_id"], "response_id": sc["response_id"]}


async def genie_poll(x: Ctx, conversation_id: str, response_id: str) -> dict:
    from backend.modules.playground import GW

    url = f"{_host()}/ai-gateway/mcp-services/{GENIE_MCP}"
    r = await GW.mcp_call(_token(x), url, "genie_poll_response",
                          {"conversation_id": conversation_id, "response_id": response_id}, timeout=60)
    sc = r.get("structuredContent") or {}
    status = (sc.get("status") or "").lower()
    link = sc.get("deep_link")
    pending = {"conversation_id": conversation_id, "response_id": response_id}
    if status in ("in_progress", "pending", "running", ""):
        steps = [s.get("title") or s.get("text") for s in (sc.get("progress_steps") or []) if isinstance(s, dict)]
        return answer("genie", "", pending=pending, progress=[s for s in steps if s][-2:],
                      actions=[{"label": "Genie One 에서 이어서 ↗", "href": link}] if link else [])
    if status != "completed":
        return answer("genie", f"Genie One 이 답하지 못했습니다 ({status}). Genie One 에서 이어서 보세요.",
                      actions=[{"label": "Genie One 에서 이어서 ↗", "href": link or f"{_host()}/one"}], conversation_id=conversation_id)
    text, src = genie_answer(sc.get("final_answer"), link)
    return answer("genie", text or "권한 있는 데이터 · 문서에서 답을 찾지 못했습니다.", sources=src,
                  actions=[{"label": "Genie One 에서 이어서 ↗", "href": link or f"{_host()}/one"}], conversation_id=conversation_id)


# ═══════════════════════════════════════════════════════════════════════════════
# 트레이스 (best effort — 답을 막지 않음)
# ═══════════════════════════════════════════════════════════════════════════════
def _tracer():
    from backend.modules.playground import Tracer

    class AssistantTracer(Tracer):
        def experiment_path(self, email: str) -> str:
            root = os.environ.get("AS_ASSISTANT_EXPERIMENT_ROOT", "/Shared/agent-studio/assistant")
            return f"{root}/{re.sub(r'[^A-Za-z0-9._@-]', '_', email)}"

    return AssistantTracer()


_TRACER = None


def write_trace(email: str, session: str | None, q: str, a: dict, t0: int, t1: int) -> None:
    global _TRACER
    if os.environ.get("AS_ASSISTANT_TRACE", "1") == "0":
        return
    _TRACER = _TRACER or _tracer()
    _TRACER.write(email, session, {"model": f"assistant/{a['route']}", "messages": [{"role": "user", "content": q}],
                                   "project": "", "t0": t0, "t1": t1, "usage": {}, "answer": a.get("text") or "",
                                   "spans": [{"name": a["path_label"], "kind": "tool", "inputs": {"question": q},
                                              "outputs": {"cards": len(a.get("cards") or []), "route": a["route"]},
                                              "t0": t0, "t1": t1}]})


# ═══════════════════════════════════════════════════════════════════════════════
# API
# ═══════════════════════════════════════════════════════════════════════════════
class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    where: str | None = Field(default=None, max_length=200, description="보고 있는 화면 (예: '홈', '플레이그라운드')")
    session_id: str | None = Field(default=None, max_length=80)
    genie_conversation_id: str | None = Field(default=None, max_length=80, description="이어 묻기 — 지난 Genie One 대화")


@router.get("/about", operation_id="assistant_about")
async def about(x: Ctx = Depends(ctx)):
    """도우미 소개 + 추천 질문(역할 · 내 과제) + 뒤에서 일하는 것."""
    ps = await _visible_projects(x)
    owns = any("owners" in project_roles(x, p) for p in ps if p["status"] == "active")
    names = [p["name"] for p in ps if p["status"] == "active" and _can_cost(x, p)]
    helper, quota = await asyncio.gather(helper_agent(), genie_quota(x.email))
    aid = helper["id"] if helper and helper["official"] else None
    return {"name": "Agent Studio 도우미", "agent_id": aid, "quota": quota,
            "registered": {"project": HELPER_PROJECT, "agent_id": (helper or {}).get("id"), "official": bool(helper and helper["official"])},
            "examples": examples_for(is_admin=x.is_admin, owns=owns, project_names=names),
            "back": [["Databricks 기능", "앱 메타(Lakebase) · UC information_schema · Genie One MCP · Discover 링크"],
                     ["권한", "묻는 사람 권한 — 볼 수 있는 것만"],
                     ["비용", f"플랫폼 운영 과제 예산 · Genie One 질문 사용자별 하루 {quota['limit']}회 ({quota['label']})"]]}


@router.post("/ask", operation_id="assistant_ask")
async def ask(body: AskIn, bg: BackgroundTasks, x: Ctx = Depends(ctx)):
    """질문 하나. 앱 자산 · 허브 · Discover 는 바로 답, Genie One 은 ``pending`` 을 돌려주고 화면이 ``/genie`` 로 이어 받음."""
    q = body.question.strip()
    t0 = time.time_ns()
    route, intent = classify(q)
    try:
        if route == "disc":
            a = ans_disc()
        elif intent == "mine":
            a = await ans_mine(x)
        elif intent.startswith("inbox:"):
            a = await ans_todo(x, intent.split(":", 1)[1])
        elif intent == "todo":
            a = await ans_todo(x)
        elif intent == "budget_blocked":
            a = await ans_budget_blocked(x)
        elif intent == "budget":
            a = await ans_budget(x, q)
        elif intent == "skill":
            a = await ans_skill(x, q)
        elif intent == "table":
            a = await ans_table(x, q)
        elif intent == "agent":
            a = await ans_agent(x, q)
        else:
            best = await best_official(x, q) if route == "hub" else None
            if best:
                locked = best.get("access") != "ok"
                a = answer("hub", f"{best['display_name']} 에 넘깁니다. 이 질문을 넣은 채 이어서 묻습니다.",
                           cards=[card("에이전트", best["display_name"], f"{best.get('project_name')} · 허브 공식", to=f"/hub/{best['id']}")],
                           actions=[{"label": "접근 요청" if locked else "이 에이전트로 이어서",
                                     "to": f"/hub/{best['id']}" if locked else f"/hub/{best['id']}/chat?q={_q(q)}"}])
            else:
                quota = await genie_quota(x.email)
                if quota["over"]:
                    a = over_limit_answer(quota)
                else:
                    ids = await genie_ask(x, q, body.genie_conversation_id)
                    await genie_count(x, ids, body.where)
                    a = answer("genie", "", pending=ids, quota=quota_view(quota["used"] + 1, quota["limit"]))
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001
        log.warning("assistant %s failed: %s", intent, f"{type(e).__name__}: {str(e)[:200]}")
        raise Problem(502, "ASSISTANT_FAILED", "답을 만들지 못했습니다 — 잠시 뒤 다시 물어 주세요", type(e).__name__) from e
    a["intent"] = intent
    a["ms"] = (time.time_ns() - t0) // 1_000_000
    if not a.get("pending"):
        bg.add_task(asyncio.to_thread, write_trace, x.email, body.session_id, q, a, t0, time.time_ns())
    return a


def _q(s: str) -> str:
    from urllib.parse import quote

    return quote(s, safe="")


@router.get("/genie", operation_id="assistant_genie_poll")
async def genie(bg: BackgroundTasks, conversation_id: str = Query(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$"),
                response_id: str = Query(min_length=8, max_length=80, pattern=r"^[A-Za-z0-9_-]+$"),
                question: str | None = Query(default=None, max_length=2000), session_id: str | None = None,
                x: Ctx = Depends(ctx)):
    """Genie One 답 이어 받기 — 끝나면 본문 · 근거 · Genie One 링크, 아니면 ``pending`` 그대로."""
    t0 = time.time_ns()
    a = await genie_poll(x, conversation_id, response_id)
    a["intent"] = "genie"
    if not a.get("pending") and question:
        bg.add_task(asyncio.to_thread, write_trace, x.email, session_id, question, a, t0, time.time_ns())
    return a
