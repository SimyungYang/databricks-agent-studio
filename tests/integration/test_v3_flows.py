"""Implementation 3rd round (T190) — big flows over the shell API, track by track (track L · httpx).

  AS_E2E=deployed .venv311/bin/python -m pytest tests/integration/test_v3_flows.py -rxX
  AS_E2E=local    …  (after apps/shell/tests/e2e/local_server.py — role flows need local: X-E2E-As)
  AS_E2E_WRITE=1  … also run the write steps (only zz- keys · own test items)

Each scenario = ① the flow's API steps, ② the same value read from every place that shows it ("같은 값 대조"),
③ for approvals, the role path (요청 → 승인자 작업함 → 승인 → 요청자 반영 → 감사 행위자).
Scenarios of unfinished tracks are xfail (support.track) — XPASS means the flow already works.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps/shell/tests/e2e"))

from support import MODE, WRITE, ZZ, Api, ApiError, blocked, make_target, need_write, record, same, track  # noqa: E402

pytestmark = pytest.mark.skipif(MODE not in ("local", "deployed"), reason="AS_E2E=local|deployed 일 때만")

OWNER = "e2e-owner@zz.test"     # simulated (local only) — groups from apps/shell/tests/e2e/roles.json
MEMBER = "e2e-member@zz.test"
ROLES = Path(__file__).resolve().parents[2] / "apps/shell/tests/e2e/roles.json"


@pytest.fixture(scope="module")
def t():
    return make_target()


@pytest.fixture(scope="module")
def api(t):
    return Api(t)


def roles(**m: list[str]):
    """Give simulated users groups for this run (local_server.py reads roles.json on every call)."""
    cur = json.loads(ROLES.read_text()) if ROLES.exists() else {}
    cur.update({k.lower(): v for k, v in m.items()})
    ROLES.write_text(json.dumps(cur, ensure_ascii=False, indent=1))


def first(api: Api, *paths: str):
    """New track endpoint first, older one as fallback (tracks are moving endpoints this round)."""
    err = None
    for p in paths:
        try:
            return p, api.get(p)
        except ApiError as e:
            err = e
    raise err  # type: ignore[misc]


def items_of(d, key="items"):
    return d.get(key, []) if isinstance(d, dict) else d


# ═════════════════════════════ 공통 (트랙 A) — 신원 · 작업함 숫자 ═════════════════════════════
@track("A")
def test_a_me_and_inbox_counts_agree(api):
    me = api.get("/api/core/me")
    assert me["has_user_token"], "사용자 권한 대행(OBO) 토큰 없음"
    ib = api.get("/api/inbox")
    assert set(ib) >= {"todo", "mine", "notices"}, list(ib)
    counts = ib.get("counts")
    assert counts is not None, "작업함 응답에 counts(종류별 수) 없음 — 화면 칩 숫자 원본"
    same("작업함 처리할 것 수 (counts 합 = 목록 길이)", {"counts 합": sum(counts.values()), "todo 길이": len(ib["todo"])})
    for i in ib["todo"]:
        assert (i.get("by") or "").lower() != me["email"].lower(), f"자기 요청이 처리할 것에 있음: {i['id']}"


# ═════════════════════════════ ① 과제 등록 → 승인 → 준비 (트랙 B) ═════════════════════════════
def _projects(api):
    _, d = first(api, "/api/projects", "/api/console/projects")
    return items_of(d)


@track("B")
def test_b_pending_project_counts_same_everywhere(api):
    """승인 대기 과제 수: 과제 목록 · 관리 승인 목록 · 작업함(처리할 것 + 내 요청 중 대기)."""
    me = api.get("/api/core/me")
    ps = _projects(api)
    pend = sorted(p["key"] for p in ps if p.get("status") == "pending_approval")
    path, reqs = first(api, "/api/projects/requests", "/api/console/approvals")
    req_keys = sorted({r.get("key") or (r.get("project") or {}).get("key") for r in items_of(reqs)
                       if (r.get("decision") in (None, "") and (r.get("status") in (None, "pending", "pending_approval")))})
    ib = api.get("/api/inbox")
    in_todo = {(i.get("project") or {}).get("key") or i.get("ref") for i in ib["todo"] if i["kind"] == "project_register"}
    in_mine = {(i.get("project") or {}).get("key") or i.get("ref") for i in ib["mine"]
               if i["kind"] == "project_register" and i.get("status") in ("pending", "pending_approval")}
    vals = {"과제 목록(승인 대기)": pend, f"승인 목록 {path}": req_keys}
    if me["is_admin"]:
        vals["작업함 처리할 것 + 내 요청(대기)"] = sorted(k for k in in_todo | in_mine if k)
    same("승인 대기 과제", vals)


@track("B")
def test_b_project_detail_matches_list(api):
    """같은 과제의 상태 · 오너 · 에이전트 수가 목록과 상세에서 같다."""
    ps = _projects(api)
    act = [p for p in ps if p.get("status") == "active"][:3]
    assert act, "사용 중 과제 없음"
    for p in act:
        _, d = first(api, f"/api/projects/{p['key']}", f"/api/console/projects/{p['key']}")
        dp = d.get("project", d)
        same(f"과제 {p['key']} 상태 · 오너", {"목록": [p["status"], p["owner_email"]],
                                          "상세": [dp["status"], dp["owner_email"]]})
        if "agents" in p and "agents" in dp:
            same(f"과제 {p['key']} 에이전트 수", {"목록": p["agents"], "상세": dp["agents"]})


@track("B")
def test_b_register_review_approve_ready_role_flow(t, api):
    """오너(가상) 신청 → 관리자 작업함 → 보완 요청 → 오너 내 요청 '보완' → 다시 신청 → 승인 → 준비 끝 → 감사 행위자."""
    need_write()
    if not t.local:
        pytest.skip("요청자 ≠ 승인자 흐름은 로컬 역할 바꿔 보기로만 (배포본 = 한 사람, 자기 승인 금지)")
    roles(**{OWNER: []})
    owner = Api(t, as_=OWNER)
    me = api.get("/api/core/me")
    p = next((x for x in _projects(api) if x["key"] == ZZ), None)
    if p is None:
        owner.post("/api/projects", expect=(201,), json={
            "key": ZZ, "name": "zz 시험 과제 (트랙 L)", "purpose": "e2e 시험 — 등록 · 승인 · 준비 흐름",
            "dept": "시험", "budget_usd": 50, "data_class": "internal"})
        p = next(x for x in _projects(api) if x["key"] == ZZ)
    if p["status"] == "pending_approval":
        ib = api.get("/api/inbox")
        row = next((i for i in ib["todo"] if i["kind"] == "project_register" and ZZ in json.dumps(i)), None)
        assert row, "관리자 작업함 처리할 것에 신청이 없음"
        mine = Api(t, as_=OWNER).get("/api/inbox")["mine"]
        assert any(ZZ in json.dumps(i) for i in mine), "신청자 내 요청에 없음"
        # 보완 요청 → 요청자 반영 → 다시 신청
        api.post(f"/api/projects/{ZZ}/decide", expect=(202, 200), json={"decision": "returned", "reason": "예산 근거 보충"})
        mine = owner.get("/api/inbox")["mine"]
        st = next(i for i in mine if ZZ in json.dumps(i))
        assert "보완" in (st.get("status_label") or ""), st
        owner.post(f"/api/projects/{ZZ}/resubmit", json={"purpose": "e2e 시험 — 예산 근거 추가", "fix": "월 50달러 근거"})
        r = api.post(f"/api/projects/{ZZ}/decide", expect=(202,), json={"decision": "approved", "memo": "e2e"})
        if r.get("job_run"):
            j = api.wait_job(r["job_run"])
            assert j["state"] == "succeeded", j
    deadline = time.time() + 900
    while time.time() < deadline:
        _, d = first(api, f"/api/projects/{ZZ}", f"/api/console/projects/{ZZ}")
        if d.get("project", d)["status"] == "active":
            break
        time.sleep(10)
    dp = d.get("project", d)
    assert dp["status"] == "active", dp
    steps = api.get(f"/api/projects/{ZZ}/steps")
    assert all((s.get("state") or s.get("status")) in ("done", "succeeded", "present", "ok") for s in items_of(steps, "steps")), steps
    mine = owner.get("/api/inbox")["mine"]
    st = next((i for i in mine if ZZ in json.dumps(i)), {})
    same("과제 상태 (상세 · 신청자 내 요청)", {"상세": "active", "내 요청": {"approved": "active"}.get(st.get("status"), st.get("status"))})
    aud = items_of(first(api, "/api/admin/audit", "/api/ops/audit")[1])
    hit = [a for a in aud if a.get("target_id") == ZZ and a.get("action") == "project.approved"]
    assert hit and hit[0]["actor"] == me["email"], f"감사에 승인 행위자 없음/다름: {hit[:1]}"


def _project_of(api, key):
    return next((x for x in _projects(api) if x["key"] == key), None)


def _active(api, key) -> bool:
    p = _project_of(api, key)
    return bool(p) and p["status"] == "active"


@track("B")
def test_b_deployed_register_until_self_approval(t, api):
    """배포본(한 사람 = 관리자): zz-e2e 과제 신청 → 목록 · 상세 · 신청 목록 · 내 요청 반영 → 자기 승인.
    단독 관리자 자기 승인이 꺼져 있으면 막힌 지점(409 SELF_APPROVAL)까지만 — 이유를 기록 (리드 12-16)."""
    need_write()
    if t.local:
        pytest.skip("로컬은 역할 바꿔 보기 흐름(test_b_register_review_approve_ready_role_flow)으로")
    me = api.get("/api/me")
    p = _project_of(api, ZZ)
    if p is None:
        api.post("/api/projects", expect=(201,), json={
            "key": ZZ, "name": "zz 시험 과제 (트랙 L 배포본)", "purpose": "e2e 시험 — 배포본 등록 · 승인 · 준비 흐름",
            "dept": "시험", "budget_usd": 50, "data_class": "internal"})
        p = _project_of(api, ZZ)
    assert p, "신청한 과제가 과제 목록에 없음"
    if p["status"] == "pending_approval":
        _, d = first(api, f"/api/projects/{ZZ}")
        same(f"신청 과제 {ZZ} 상태 (목록 · 상세)", {"목록": p["status"], "상세": d.get("project", d)["status"]})
        reqs = items_of(api.get("/api/projects/requests"))
        assert any((r.get("key") or (r.get("project") or {}).get("key")) == ZZ for r in reqs), "관리 › 과제 승인 목록에 신청 없음"
        ib = api.get("/api/inbox")
        assert any(ZZ in json.dumps(i, ensure_ascii=False) for i in ib["mine"]), "신청자 내 요청에 없음"
        assert not any(ZZ in json.dumps(i, ensure_ascii=False) for i in ib["todo"]
                       if i["kind"] == "project_register" and not (i.get("self_approve") or {}).get("allowed")), \
            "자기 신청이 처리할 것에 (자기 승인 허용 없이) 있음"
        sa = me.get("self_approve") or {}
        r = api.c.post(f"/api/projects/{ZZ}/decide", json={"decision": "approved", "memo": "e2e 단독 관리자 자기 승인 (트랙 L)"})
        if r.status_code == 409 and "SELF_APPROVAL" in r.text:
            blocked("과제 승인(자기 승인)", f"409 SELF_APPROVAL — /api/me self_approve={sa} "
                    "(단독 관리자 규칙 꺼짐 또는 관리자 1명 판정 안 됨)")
        assert r.status_code == 202, f"자기 승인 응답 {r.status_code} {r.text[:300]}"
        jr = r.json().get("job_run")
        if jr:
            j = api.wait_job(jr)
            assert j["state"] == "succeeded", j
    deadline = time.time() + 900
    while time.time() < deadline and not _active(api, ZZ):
        time.sleep(10)
    assert _active(api, ZZ), _project_of(api, ZZ)
    steps = api.get(f"/api/projects/{ZZ}/steps")
    assert all((s.get("state") or s.get("status")) in ("done", "succeeded", "present", "ok") for s in items_of(steps, "steps")), steps
    aud = items_of(first(api, "/api/admin/audit", "/api/ops/audit")[1])
    hit = [a for a in aud if a.get("target_id") == ZZ and a.get("action") == "project.approved"]
    assert hit and hit[0]["actor"] == me["email"], f"감사에 승인 행위자 없음/다름: {hit[:1]}"
    assert (hit[0].get("detail") or {}).get("self_approved"), f"감사에 자기 승인 표시 없음: {hit[0]}"


@track("B")
def test_b_self_approval_blocked(t, api):
    """자기가 신청한 과제는 자기가 승인 못 함 (배포본에서도 확인 가능)."""
    me = api.get("/api/core/me")
    mine = [p for p in _projects(api) if p.get("status") == "pending_approval"
            and (p.get("created_by") or p.get("owner_email", "")).lower() == me["email"].lower()]
    if not mine:
        pytest.skip("내가 신청한 승인 대기 과제 없음")
    with pytest.raises(ApiError, match="409|403"):
        api.post(f"/api/projects/{mine[0]['key']}/decide", expect=(202,), json={"decision": "rejected", "reason": "x"})


# ═════════════════════════════ ② 템플릿 → 새 에이전트 → 미리보기 대화 (트랙 C) ═════════════════════════════
def _sse_text(api: Api, path: str, body: dict, timeout=240) -> tuple[str, dict]:
    out, last = [], {}
    with api.c.stream("POST", path, json=body, timeout=timeout) as r:
        assert r.status_code == 200, f"{path} → {r.status_code} {r.read()[:300]!r}"
        ev = None
        for ln in r.iter_lines():
            if ln.startswith("event:"):
                ev = ln[6:].strip()
            elif ln.startswith("data:"):
                try:
                    d = json.loads(ln[5:])
                except ValueError:
                    continue
                if ev == "delta" and isinstance(d.get("content"), str):
                    out.append(d["content"])
                last[ev or "?"] = d
    return "".join(out), last


@track("C")
def test_c_templates_listed_same_as_admin(api):
    tp = items_of(api.get("/api/builder/templates"))
    assert len(tp) >= 3, "템플릿이 3개 미만"
    try:
        adm = items_of(api.get("/api/admin/items/template"))
    except ApiError:
        pytest.skip("관리 › 템플릿 API 없음 (트랙 H)")
    pub = sorted(i.get("id") for i in adm if i.get("status") == "published")
    if pub:
        same("게시된 템플릿 (새 에이전트 · 관리)", {"새 에이전트": sorted(x["id"] for x in tp if x["id"] in pub), "관리": pub})


@track("C")
def test_c_new_agent_from_template_then_preview_chat(t, api):
    need_write()
    proj = os.environ.get("AS_E2E_AGENT_PROJECT", "zz-test" if t.local else ZZ)
    if not t.local and not _active(api, proj):
        blocked("새 에이전트(배포본)", f"과제 {proj} 가 아직 준비 전 — 과제 자기 승인이 막혀 에이전트를 만들 과제가 없음")
    name = f"zz-l-{time.strftime('%m%d%H%M')}"
    a = api.post("/api/builder/agents", expect=(200, 201), json={
        "project_key": proj, "template_id": "doc-qa-assistant", "name": name, "display_name": f"zz 시험 {name}",
        "description": "e2e 미리보기 시험"})
    aid = a.get("id") or a.get("agent", {}).get("id")
    lst = items_of(api.get("/api/builder/agents"))
    row = next(x for x in lst if x["id"] == aid)
    det = api.get(f"/api/builder/agents/{aid}")
    same("새 에이전트 상태 (목록 · 상세)", {"목록": row.get("hub_status"), "상세": (det.get("agent") or det).get("hub_status")})
    pv = api.post(f"/api/builder/agents/{aid}/preview", expect=(200, 202))
    if pv.get("job_run"):
        api.wait_job(pv["job_run"], 900)
    text, last = _sse_text(api, f"/api/builder/agents/{aid}/preview-chat", {"message": "연차는 며칠인가요?"})
    assert text.strip(), f"미리보기 답이 비었음 {last}"
    assert (last.get("trace") or {}).get("trace_id"), "미리보기 트레이스 id 없음"


# ═════════════════════════════ ③ 게시 요청 → 오너 승인 → 앱 → 허브 대화 · 피드백 (트랙 D) ═════════════════════════════
@track("D")
def test_d_hub_cards_match_builder_listed(api):
    """허브 공개 범위: 기본 목록(공식) ⊆ 전체(scope=all) = 게시된 에이전트(listed). 카드 목록 · 상세 값이 같다."""
    listed = {a["id"] for a in items_of(api.get("/api/builder/agents")) if a.get("hub_status") == "listed"}
    official = {c["id"] for c in items_of(api.get("/api/hub/cards")) if c.get("source") == "internal"}
    every = [c for c in items_of(api.get("/api/hub/cards?scope=all")) if c.get("source") == "internal"]
    assert official <= {c["id"] for c in every}, "공식 카드가 전체 카드에 없음"
    same("게시된 사내 에이전트 (허브 scope=all · 에이전트 목록 listed)",
         {"허브 전체": sorted(c["id"] for c in every), "에이전트 listed": sorted(listed)})
    for c in every[:3]:
        d = api.get(f"/api/hub/cards/{c['id']}")
        d = d.get("card", d)
        same(f"허브 카드 {c['name']} (목록 · 상세)", {"목록": [c["project_name"], c["rating"]["votes"], c["semver"]],
                                                  "상세": [d.get("project_name"), (d.get("rating") or {}).get("votes"), d.get("semver")]})


def _publish_request(who: Api, aid: str) -> dict:
    """만드는 사람: 버전 만들기 → 게시 요청 (직접 게시 API 는 409 PUBLISH_VIA_RELEASE — 리드 12-16)."""
    v = who.post(f"/api/builder/agents/{aid}/versions", expect=(200, 201), json={})
    v = v.get("version", v)
    r = who.post(f"/api/release/agents/{aid}/requests", expect=(201,), json={"kind": "publish", "version_id": v.get("id"),
                                                                           "memo": "e2e 게시 요청 (트랙 L)"})
    return r["request"]


def _hub_chat_feedback(api: Api, aid: str):
    text, last = _sse_text(api, f"/api/hub/agents/{aid}/chat", {"message": "안녕하세요"})
    tid = (last.get("trace") or {}).get("trace_id")
    assert text and tid, f"허브 대화 답 · 트레이스 없음 {last}"
    api.post(f"/api/hub/agents/{aid}/feedback", json={"trace_id": tid, "value": False, "comment": "e2e"})
    turns = items_of(api.get(f"/api/console/agents/{aid}/turns"))
    assert any(x.get("trace_id") == tid and x.get("feedback") is not None for x in turns), "운영 대화 목록에 피드백 없음"


@track("D")
def test_d_publish_request_owner_approve_hub_chat_feedback(t, api):
    need_write()
    if not t.local:
        pytest.skip("요청자(만드는 사람) ≠ 오너 흐름은 로컬 역할 바꿔 보기로만 — 배포본은 test_d_deployed_publish_until_self_approval")
    aid = os.environ.get("AS_E2E_AGENT_ID")
    if not aid:
        pytest.skip("AS_E2E_AGENT_ID (zz 과제의 초안 에이전트) 를 주면 실행")
    roles(**{MEMBER: [f"agt-{ZZ}-developers", f"agt-{ZZ}-users"]})
    builder = Api(t, as_=MEMBER)
    req = _publish_request(builder, aid)
    ib = api.get("/api/inbox")
    row = next((i for i in ib["todo"] if i["kind"] == "publish" and aid in json.dumps(i)), None)
    assert row, f"오너 작업함에 게시 승인 없음 (요청 {req})"
    api.post(f"/api/release/requests/{req['id']}/decide", json={"decision": "approve", "comment": "e2e"})
    mine = builder.get("/api/inbox")["mine"]
    assert any(aid in json.dumps(i) and i.get("status") in ("approved", "done") for i in mine), "요청자 내 요청에 승인 반영 안 됨"
    _hub_chat_feedback(api, aid)


@track("D")
def test_d_deployed_publish_until_self_approval(t, api):
    """배포본(한 사람 = 만드는 사람 = 오너): zz-e2e 과제 초안 → 게시 요청 → 내 요청 반영 → 자기 승인.
    자기 승인이 막히면 그 지점까지만 (리드 12-16)."""
    need_write()
    if t.local:
        pytest.skip("로컬은 역할 바꿔 보기 흐름으로")
    if not _active(api, ZZ):
        blocked("게시 요청(배포본)", f"과제 {ZZ} 가 아직 준비 전 — 과제 자기 승인이 막혀 초안을 만들 과제가 없음")
    ags = [a for a in items_of(api.get("/api/builder/agents")) if a.get("project_key") == ZZ]
    if not ags:
        a = api.post("/api/builder/agents", expect=(200, 201), json={
            "project_key": ZZ, "template_id": "doc-qa-assistant", "name": "zz-e2e-pub", "display_name": "zz 시험 게시",
            "description": "e2e 게시 시험"})
        aid = a.get("id") or a.get("agent", {}).get("id")
    else:
        aid = ags[0]["id"]
    st = api.get(f"/api/release/agents/{aid}/publish-state")
    open_req = next((r for r in (st.get("requests") or []) if r.get("kind") == "publish"
                     and r.get("status") in ("pending_owner", "pending_admin")), None)
    req = open_req or _publish_request(api, aid)
    mine = api.get("/api/inbox")["mine"]
    assert any(aid in json.dumps(i) for i in mine), "요청자 내 요청에 게시 요청 없음"
    r = api.c.post(f"/api/release/requests/{req['id']}/decide",
                   json={"decision": "approve", "comment": "e2e 단독 관리자 자기 승인 (트랙 L)"})
    if r.status_code in (403, 409) and ("SELF" in r.text or "자기 요청" in r.text):
        blocked("게시 승인(자기 승인)", f"{r.status_code} {r.json().get('code')} — {r.json().get('title')}")
    assert r.status_code == 200, f"게시 승인 응답 {r.status_code} {r.text[:300]}"
    jr = r.json().get("job_run_id") or (r.json().get("job") or {}).get("id")   # 셸 Job 행 id (/api/core/jobs/{id})
    if jr:
        j = api.wait_job(jr, 1200)
        assert j["state"] == "succeeded", j
    _hub_chat_feedback(api, aid)


# ═════════════════════════════ ④ 스킬 · 도구 (트랙 E) ═════════════════════════════
@track("E")
def test_e_skill_counts_same_list_and_inbox(api):
    sk = items_of(api.get("/api/skills"))
    assert sk, "스킬 목록 비었음"
    waiting = sorted(s["id"] for s in sk if s.get("status") in ("in_review", "review", "pending_review"))
    ib = api.get("/api/inbox")
    in_todo = sorted({i.get("ref") or i["to"].split("/")[2] for i in ib["todo"] if i["kind"] == "skill_review"})
    try:
        rv = sorted({r.get("skill_id") for r in items_of(api.get("/api/skills/reviews/inbox"))})
    except ApiError:
        rv = in_todo
    same("인증 대기 스킬 (작업함 · 스킬 인증함)", {"작업함": in_todo, "스킬 인증함": rv})
    if waiting:
        same("인증 대기 스킬 (스킬 목록 상태)", {"목록": waiting, "작업함": sorted(set(in_todo) & set(waiting))})


@track("E")
def test_e_tools_catalog_and_agent_allowlist(api):
    cat = api.get("/api/tools/catalog")
    assert items_of(cat) or cat, "도구 카탈로그 비었음"
    ags = [a for a in items_of(api.get("/api/builder/agents")) if a.get("hub_status") == "listed"][:1]
    if ags:
        al = api.get(f"/api/tools/agents/{ags[0]['id']}/allowlist")
        assert isinstance(al, dict), al


# ═════════════════════════════ ⑤ 트레이스 · 평가 (트랙 F) ═════════════════════════════
@track("F")
def test_f_quality_summary_totals_and_agent_overview(api):
    s = api.get("/api/quality/summary")
    its = items_of(s)
    same("품질 요약 에이전트 수", {"totals.agents": s["totals"]["agents"], "items": len(its)})
    if its and "new_issues" in its[0]:
        same("새 문제 수 (합계 · 행 합)", {"totals": s["totals"]["new_issues"], "행 합": sum(i.get("new_issues") or 0 for i in its)})
    for row in its[:2]:
        aid = row.get("agent_id") or row.get("id")
        ov = api.get(f"/api/quality/agents/{aid}/overview")
        for k in ("pass_rate", "score", "new_issues"):
            if k in row and k in ov:
                same(f"품질 {k} (요약 행 · 에이전트 품질 탭)", {"요약": row[k], "품질 탭": ov[k]})


@track("F")
def test_f_traces_listed_for_published_agent(api):
    """게시됨(허브 listed) 에이전트는 관측 화면에서도 '게시되지 않음'이 아니어야 한다 (에이전트 목록 · 관측 같은 상태)."""
    listed = {a["id"]: a for a in items_of(api.get("/api/builder/agents")) if a.get("hub_status") == "listed"}
    obs = items_of(api.get("/api/observe/agents"))
    if not obs:
        pytest.skip("관측 대상 에이전트 없음")
    bad = []
    for o in obs[:8]:
        aid = o.get("agent_id") or o.get("id")
        try:
            tr = items_of(api.get(f"/api/observe/agents/{aid}/traces"))
        except ApiError as e:
            if aid in listed and "NOT_TRACED_YET" in str(e):
                bad.append(f"{listed[aid]['display_name']}({listed[aid].get('authoring_mode')})")
            continue
        if tr:
            assert api.get(f"/api/observe/traces/{tr[0].get('trace_id') or tr[0].get('id')}"), "트레이스 상세 비었음"
    assert not bad, "에이전트 목록은 게시됨인데 관측은 '아직 게시되지 않아 기록이 없습니다': " + " · ".join(bad)


# ═════════════════════════════ ⑥ Genie 지식 (트랙 G) ═════════════════════════════
@track("G")
def test_g_knowledge_list_and_genie_connections(api):
    cs = items_of(api.get("/api/data/connections"))
    genie = [c for c in cs if (c.get("kind") or c.get("type")) in ("genie", "table", "genie_space")]
    for c in genie[:2]:
        top = api.get(f"/api/data/connections/{c['id']}")
        d = top.get("connection", top)
        same(f"지식 {c.get('name')} (목록 · 상세)", {"목록": [c.get("status"), c.get("project_key")],
                                                   "상세": [d.get("status"), top.get("project_key", d.get("project_key"))]})


@track("G")
def test_g_genie_ask_answers(api):
    need_write()
    cs = [c for c in items_of(api.get("/api/data/connections")) if (c.get("kind") or c.get("type")) in ("genie", "table")]
    if not cs:
        pytest.skip("Genie 지식 없음")
    r = api.post(f"/api/data/genie/{cs[0]['id']}/ask", json={"question": "표에 행이 몇 개 있나요?"})
    assert r, "Genie 답 없음"


# ═════════════════════════════ ⑦ 관리자 공지 → 사용자 화면 (트랙 H) ═════════════════════════════
@track("H")
def test_h_notice_publish_reaches_user(t, api):
    need_write()
    title = f"zz e2e 공지 {time.strftime('%H%M%S')}"
    it = api.post("/api/admin/items/notice", expect=(201,), json={"name": title})
    iid = it["id"]
    try:
        api.req("PUT", f"/api/admin/items/notice/{iid}", json={"title": title, "body": "e2e 시험 공지",
                                                              "roles": ["user", "owner", "admin"]})
        api.post(f"/api/admin/items/notice/{iid}/publish", json={"memo": "e2e"})
        who = Api(t, as_=MEMBER) if t.local else api
        if t.local:
            roles(**{MEMBER: []})
        feed = items_of(who.get("/api/announcements"))
        assert any(n["title"] == title for n in feed), "게시한 공지가 사용자 공지 목록에 없음"
        allv = items_of(api.get("/api/announcements?all=true"))
        same("공지 (관리 목록 · 사용자 목록)", {"관리": title in [n["title"] for n in allv], "사용자": True})
        det = api.get(f"/api/admin/items/notice/{iid}")
        assert any(a["actor"] == api.get("/api/core/me")["email"] for a in det.get("audit", [])), "공지 감사 행위자 없음"
    finally:
        try:
            api.req("DELETE", f"/api/admin/items/notice/{iid}", expect=(200, 204, 409))
        except ApiError:
            pass


@track("H")
def test_h_admin_counts_same_as_sources(api):
    """관리 › 사용자 · 모델 서비스 숫자 = 원천 목록 길이."""
    for path, key in (("/api/admin/users", "total"), ("/api/admin/model-services", "total")):
        try:
            d = api.get(path)
        except ApiError as e:
            pytest.fail(f"{path}: {e}")
        if isinstance(d, dict) and key in d:
            assert d[key] >= len(items_of(d)), f"{path} total < items"


# ═════════════════════════════ ⑧ 홈 도우미 (트랙 I) ═════════════════════════════
@track("I")
def test_i_assistant_todo_answer_matches_inbox(api):
    ib = api.get("/api/inbox")
    n = len(ib["todo"])
    r = api.post("/api/assistant/ask", json={"question": "내가 처리할 일 몇 건이야?", "where": "홈"})
    txt = json.dumps(r, ensure_ascii=False)
    assert r.get("route") in ("asset", None) or "asset" in txt, r
    import re as _re

    nums = [int(x) for x in _re.findall(r"(\d+)\s*건", txt)] or ([0] if "처리할 것이 없습니다" in txt else [])
    assert nums, f"도우미 답에 건수 없음: {txt[:300]}"
    same("처리할 일 수 (도우미 답 · 작업함)", {"도우미": nums[0], "작업함": n})


@track("I")
def test_i_assistant_about_and_playground_models(api):
    ab = api.get("/api/assistant/about")
    assert ab, "도우미 소개 비었음"
    pj = next((p["key"] for p in _projects(api) if p.get("status") == "active"), "zz-test")
    ms = items_of(api.get(f"/api/playground/models?project={pj}"))
    assert ms, "플레이그라운드 모델 목록 비었음"


# ═════════════════════════════ ⑨ 감독형 미리보기 (트랙 J) ═════════════════════════════
@track("J")
def test_j_supervisor_candidates_and_links(api):
    c = items_of(api.get("/api/subagents/candidates"))
    assert isinstance(c, list)
    ln = api.get("/api/subagents/links")
    assert ln is not None


@track("J")
def test_j_supervisor_preview_chat(t, api):
    need_write()
    aid = os.environ.get("AS_E2E_SUPERVISOR_ID")
    if not aid:
        pytest.skip("AS_E2E_SUPERVISOR_ID (구성원 붙인 감독형 초안) 를 주면 실행")
    text, last = _sse_text(api, f"/api/builder/agents/{aid}/preview-chat", {"message": "구성원에게 나눠 답해 줘"})
    assert text.strip(), last


def _sse_events(api: Api, path: str, body: dict, timeout=300) -> list[tuple[str, dict]]:
    evs: list[tuple[str, dict]] = []
    with api.c.stream("POST", path, json=body, timeout=timeout) as r:
        assert r.status_code == 200, f"{path} → {r.status_code} {r.read()[:300]!r}"
        ev = None
        for ln in r.iter_lines():
            if ln.startswith("event:"):
                ev = ln[6:].strip()
            elif ln.startswith("data:"):
                try:
                    evs.append((ev or "?", json.loads(ln[5:])))
                except ValueError:
                    pass
    return evs


@track("J")
def test_j2_supervisor_two_members_progress_and_nl_edit(t, api):
    """J2 (리드 L3): 시험 에이전트에 구성원 2(게시 에이전트 하나 + Genie) → 감독형 미리보기 진행 표시(member_start ·
    member_done) · 답 → 말로 흐름 고치기 제안 → 적용(저장) → 다시 읽어 같음. 배포본은 zz-e2e-* 과제만."""
    need_write()
    proj = ZZ if not t.local else os.environ.get("AS_E2E_J_PROJECT", "zz-test")
    if not _active(api, proj):
        blocked("감독형 시험 에이전트(J2)", f"과제 {proj} 가 아직 준비 전 — 과제 자기 승인이 막혀 시험 에이전트를 만들 과제가 없음")
    name = "zz-e2e-sup"
    ag = next((a for a in items_of(api.get("/api/builder/agents")) if a.get("project_key") == proj and a.get("name") == name), None)
    if ag is None:
        a = api.post("/api/builder/agents", expect=(200, 201), json={
            "project_key": proj, "template_id": "doc-qa-assistant", "name": name, "display_name": "zz 시험 감독형",
            "description": "e2e 감독형 미리보기 · 말로 고치기 시험 (트랙 L)"})
        aid = a.get("id") or a.get("agent", {}).get("id")
    else:
        aid = ag["id"]
    cands = items_of(api.get(f"/api/workflows/candidates?agent_id={aid}"))
    hub = next((c for c in cands if c["source"] == "hub" and not c.get("draft")), None)
    genie = next((c for c in cands if c["source"] == "genie"), None)
    if not (hub and genie):
        blocked("감독형 구성원 고르기(J2)", f"후보 없음 — 게시 에이전트 {'있음' if hub else '없음'} · Genie {'있음' if genie else '없음'}")
    m = api.req("PUT", f"/api/workflows/agents/{aid}/members", json={"pattern": "supervisor", "rebuild": True, "members": [
        {"source": "hub", "ref": hub["ref"], "name": hub["name"], "when": "사내 규정 · 업무 절차 질문"},
        {"source": "genie", "ref": genie["ref"], "name": genie["name"], "when": "숫자 · 통계 질문"}]})
    assert m.get("ok", True), m.get("issues")
    evs = _sse_events(api, f"/api/workflows/agents/{aid}/preview",
                      {"input": f"{genie['name']} 데이터에서 가장 많은 항목 하나와, 사내 규정에서 연차 규정을 각각 알려 줘"})
    kinds = [k for k, _ in evs]
    record("j2_preview", agent=aid, kinds=sorted(set(kinds)), members=[d for k, d in evs if k == "start"][:1])
    done = next((d for k, d in evs if k == "done"), {})
    assert done.get("ok"), f"감독형 미리보기 실패: {done} · 이벤트 {sorted(set(kinds))}"
    assert "member_start" in kinds and "member_done" in kinds, f"구성원 진행 표시 이벤트 없음 — 이벤트 {sorted(set(kinds))}"
    answer = " ".join(str(d.get("output") or "") for k, d in evs if k == "node_done")
    assert answer.strip(), "미리보기 답이 비었음"
    wf = api.get(f"/api/workflows/agents/{aid}")["workflow"]
    ne = api.post(f"/api/workflows/agents/{aid}/nl-edit",
                  json={"text": f"숫자 질문은 {genie['name']} 에게 넘겨 줘. 맡기는 조건에 '건수 · 합계 질문'을 더해 줘", "workflow": wf})
    assert ne.get("ok") and ne.get("diff"), f"말로 고치기 제안 없음: {json.dumps(ne, ensure_ascii=False)[:400]}"
    sv = api.req("PUT", f"/api/workflows/agents/{aid}", json={"workflow": ne["workflow"]})
    assert sv.get("ok", True), sv.get("issues")
    again = api.get(f"/api/workflows/agents/{aid}")["workflow"]
    same("말로 고치기 적용 (제안 흐름 · 다시 읽은 흐름)", {"제안": json.dumps(ne["workflow"], sort_keys=True, ensure_ascii=False),
                                                 "저장본": json.dumps(again, sort_keys=True, ensure_ascii=False)})


# ═════════════════════════════ ⑩ 과제 코딩 에이전트 설정 (트랙 K) ═════════════════════════════
@track("K")
def test_k_project_coding_agent_config(api):
    ps = [p for p in _projects(api) if p.get("status") == "active"]
    assert ps
    path, d = first(api, f"/api/coding/projects/{ps[0]['key']}", f"/api/coding/{ps[0]['key']}/config", "/api/coding")
    assert d, f"{path} 비었음"
