"""배포된 셸에서 화면이 부르는 순서 그대로 실측하는 시나리오 (사용자 OAuth 토큰, 목업 없음).

  DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest tests/integration/test_scenarios.py -s -k skill

시나리오
  a) 스킬: 만들기 → 검증 → 시험 → 인증 → 게시 → Skills MCP 확인 → 빌더에 붙여 게시 → 허브 대화에서 load_skill
  b) 데이터: 표 3개 + 문서 폴더 → 블록 2개 → 에이전트에 붙여 게시 → 허브 대화에서 문서 검색 + Genie
  c) 품질: 문제함 → 정답 → 데이터셋 → 스코어러 → 평가 → 비교 → 게이트
각 단계 결과는 STEP 줄로 출력합니다 (보고용 표의 원천).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid

import httpx
import pytest

PROFILE = os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")
SHELL = os.environ.get("AS_SHELL_URL", "https://agent-studio-shell-<workspace-id>.aws.databricksapps.com")
pytestmark = pytest.mark.skipif(os.environ.get("AS_SKIP_API") == "1", reason="AS_SKIP_API=1")


def _token() -> str:
    out = subprocess.run(["databricks", "auth", "token", "-p", PROFILE], capture_output=True, text=True,
                         check=True).stdout
    return json.loads(out)["access_token"]


@pytest.fixture(scope="module")
def c() -> httpx.Client:
    return httpx.Client(base_url=SHELL, headers={"Authorization": f"Bearer {_token()}"}, timeout=300)


def step(name: str, ok: bool, detail: str = "") -> None:
    print(f"STEP {'OK ' if ok else 'FAIL'} | {name} | {detail}"[:400], flush=True)


def project(c: httpx.Client) -> str:
    return os.environ.get("AS_TEST_PROJECT") or next(
        p["key"] for p in c.get("/api/core/me").json()["projects"] if p["status"] == "active")


def wait(fn, done, limit_s: int = 900, every: float = 5):
    t, last = time.time(), None
    while time.time() - t < limit_s:
        last = fn()
        if done(last):
            return last
        time.sleep(every)
    return last


def chat(c: httpx.Client, agent_id: str, text: str) -> dict:
    out = {"text": "", "events": []}
    with c.stream("POST", f"/api/hub/agents/{agent_id}/chat", json={"message": text}, timeout=600) as r:
        assert r.status_code == 200, r.read()[:300]
        ev = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:") and ev:
                d = json.loads(line[5:])
                out["events"].append(ev)
                if ev == "delta":
                    out["text"] += d.get("content", "")
                elif ev in ("turn", "done", "error"):
                    out[ev] = d
    return out


def trace_tools(c: httpx.Client, trace_id: str, agent_id: str) -> list[str]:
    """Span names of a trace through the observe menu (what the 관측 screen shows)."""
    r = wait(lambda: c.get(f"/api/observe/traces/{trace_id}", params={"agent_id": agent_id}),
             lambda r: r.status_code == 200, limit_s=90, every=6)
    if r.status_code != 200:
        return [f"(trace {r.status_code})"]
    names = []

    def walk(o):
        if isinstance(o, dict):
            if isinstance(o.get("name"), str):
                names.append(o["name"])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(r.json())
    return names


def publish_agent(c: httpx.Client, agent_id: str) -> bool:
    v = c.post(f"/api/builder/agents/{agent_id}/versions")
    if v.status_code not in (200, 201):
        step("버전 확정", False, v.text[:200])
        return False
    vid = v.json()["version"]["id"]
    p = c.post(f"/api/builder/agents/{agent_id}/publish", json={"version_id": vid})
    if p.status_code != 202:
        step("게시 요청", False, p.text[:200])
        return False
    j = wait(lambda: c.get(f"/api/core/jobs/{p.json()['job_run']}").json(), lambda j: j["state"] in ("succeeded", "failed"))
    step("에이전트 게시 Job", j["state"] == "succeeded", j.get("error") or j["state"])
    time.sleep(35)  # runtime placement cache TTL
    return j["state"] == "succeeded"


# ── a) 스킬 ──────────────────────────────────────────────────────────────────────────────────────────
SKILL_BODY = """# 숫자 답변 요령

1. 숫자를 답할 때는 단위와 기준 시점을 함께 말한다.
2. 마지막 줄에 `확인 기준: <무엇을 보고 답했는지>` 를 붙인다.
3. 모르는 값은 추측하지 않고 "확인할 수 없습니다"라고 말한다.
"""


def test_a_skill_studio_to_hub(c):
    key = project(c)
    name = f"number-answer-{uuid.uuid4().hex[:4]}"
    r = c.post("/api/skills/validate", json={"name": name, "description": "숫자를 답할 때 단위 · 기준 시점 · 확인 기준을 붙이는 요령",
                                              "body": SKILL_BODY})
    step("검증", r.status_code == 200 and r.json().get("ok"), json.dumps(r.json(), ensure_ascii=False)[:200])
    r = c.post("/api/skills", json={"project_key": key, "name": name, "body": SKILL_BODY, "risk": "read",
                                    "description": "숫자를 답할 때 단위 · 기준 시점 · 확인 기준을 붙이는 요령. 숫자 · 건수 · 금액 질문에 쓴다"})
    step("스킬 만들기", r.status_code == 201, r.text[:200])
    assert r.status_code == 201
    sid = r.json()["skill"]["id"]
    v = c.post(f"/api/skills/{sid}/versions")
    step("버전 고정", v.status_code in (200, 201), v.text[:200])
    vid = v.json()["version"]["id"]
    t = c.post(f"/api/skills/{sid}/versions/{vid}/tests", json={"cases": [
        {"question": "지난달 예약 건수는 몇 건이야?", "should_trigger": True},
        {"question": "안녕? 오늘 기분 어때", "should_trigger": False}]})
    step("시험 요청", t.status_code == 202, t.text[:200])
    d = wait(lambda: c.get(f"/api/skills/{sid}").json(), lambda d: d["tests"] and d["tests"][0]["status"] in ("succeeded", "failed"))
    st = d["tests"][0] if d["tests"] else {}
    step("시험 Job", st.get("status") == "succeeded", json.dumps(d["versions"][0].get("test_summary") or st, ensure_ascii=False)[:250])
    rv = c.post(f"/api/skills/{sid}/versions/{vid}/review", json={})
    step("인증 (읽기 위험도 = 자체 인증)", rv.status_code in (200, 202) and rv.json().get("status") == "certified", rv.text[:200])
    pb = c.post(f"/api/skills/{sid}/versions/{vid}/publish")
    step("게시 요청", pb.status_code == 202, pb.text[:200])
    d = wait(lambda: c.get(f"/api/skills/{sid}").json(),
             lambda d: d["versions"][0]["status"] in ("published", "failed"))
    vv = d["versions"][0]
    step("UC 스킬 게시 Job", vv["status"] == "published", json.dumps(vv.get("publish_result") or {}, ensure_ascii=False)[:250])
    mc = c.get(f"/api/skills/{sid}/mcp-check")
    step("Skills MCP 목록 확인 (OBO)", mc.status_code == 200 and bool(mc.json().get("visible")),
         json.dumps({k: mc.json().get(k) for k in ("visible", "read_tools", "error")}, ensure_ascii=False)[:250])
    ref = d["skill"]["uc_name"]
    cat = [s["ref"] for s in c.get(f"/api/skills/catalog?project={key}").json()["items"]]
    step("빌더 스킬 목록에 보임", ref in cat, ref)
    a = c.post("/api/builder/agents", json={"project_key": key, "template_id": "business-data-assistant",
                                            "name": f"skill-e2e-{uuid.uuid4().hex[:4]}", "display_name": "스킬 시나리오 비서",
                                            "skills": [ref], "authoring_mode": "skill",
                                            "prompt": "너는 업무 데이터 비서다. 숫자 질문이면 먼저 load_skill 로 스킬을 읽고 그 요령대로 답한다."})
    step("빌더에 붙여 에이전트 만들기", a.status_code == 201, a.text[:200])
    aid = a.json()["agent"]["id"]
    assert publish_agent(c, aid)
    out = chat(c, aid, "숫자 답변 요령 스킬을 불러서, 그 요령의 핵심 세 가지를 알려 주세요.")
    ok = out.get("done", {}).get("status") == "completed"
    step("허브 대화", ok, (out.get("error") or {}).get("message", "") or out["text"][:150])
    names = trace_tools(c, out["done"]["trace_id"], aid) if out.get("done", {}).get("trace_id") else []
    step("트레이스에 load_skill", any("load_skill" in n or "skill.load" in n for n in names), ",".join(sorted(set(names)))[:250])
    assert ok


# ── b) 데이터 연결 ─────────────────────────────────────────────────────────────────────────────────────
TABLES = ["samples.wanderbricks.bookings", "samples.wanderbricks.properties", "samples.wanderbricks.destinations"]


def _conn(c, key, name):
    return next((x for x in c.get(f"/api/data/connections?project={key}").json()["items"] if x["name"] == name), None)


def _ready(c, cid):
    def get():
        r = c.get(f"/api/data/connections/{cid}")
        return r.json() if r.status_code == 200 else {"connection": {"status": f"HTTP {r.status_code}"}, "runs": [], "raw": r.text[:300]}

    return wait(get, lambda d: d["connection"]["status"] in ("ready", "failed")
                and not any(r["status"] in ("queued", "running") for r in d["runs"]), limit_s=2700, every=20)


def test_b_tables_and_documents_to_hub(c):
    key = project(c)
    schema = f"agt_{key.replace('-', '_')}"
    g = _conn(c, key, "sc_bookings")
    if g is None:
        r = c.post("/api/data/genie/draft", json={"project": key, "tables": TABLES})
        step("표 3개 → AI 초안", r.status_code == 200, r.text[:150])
        draft = r.json()["draft"]
        r = c.post("/api/data/genie", json={"project": key, "name": "sc_bookings", "display_name": "숙박 예약 데이터",
                                            "tables": TABLES, **draft, "test_questions": ["예약 건수가 가장 많은 여행지 3곳은?"]})
        step("정형 블록 등록 (데이터 질문 에이전트 만들기 Job)", r.status_code == 202, r.text[:150])
        g = r.json()["connection"]
    doc = _conn(c, key, "regs")
    if doc is None:
        r = c.post("/api/data/documents", json={
            "project": key, "name": "regs", "display_name": "사내 규정",
            "source": f"/Volumes/agent_studio/{schema}/knowledge/regs", "parse_figures": False,
            "meta_fields": [{"name": "department", "description": "주관 부서"}], "schedule": None, "evalset_n": 12})
        step("문서 블록 등록 (수집 Job)", r.status_code == 202, r.text[:150])
        doc = r.json()["connection"]
    gd, dd = _ready(c, g["id"]), _ready(c, doc["id"])
    step("정형 블록 준비", gd["connection"]["status"] == "ready", str(gd["connection"].get("resource_ref")))
    step("문서 블록 준비", dd["connection"]["status"] == "ready",
         f"{dd['connection'].get('resource_ref')} chunks={dd['connection']['config'].get('chunks')}")
    assert gd["connection"]["status"] == "ready" and dd["connection"]["status"] == "ready", (gd["runs"][:1], dd["runs"][:1])
    a = c.post(f"/api/data/genie/{g['id']}/ask", json={"question": "숙소 유형별 숙소 수는?"}).json()
    step("시험 질문 (내 권한)", a.get("status") == "COMPLETED", f"{a.get('seconds')}s")
    s = c.post(f"/api/data/documents/{doc['id']}/search", json={"question": "HR-WK-010 재택 몇 번?"}).json()
    top = (s.get("hits") or [{}])[0]
    step("시험 검색 (내 그룹)", top.get("doc_code") == "HR-WK-010", f"{top.get('doc_code')} via {top.get('via')} {s.get('ms')}ms")
    frag = c.post("/api/data/presets/combined", json={"connections": [g["id"], doc["id"]]}).json()
    r = c.post("/api/builder/agents", json={"project_key": key, "name": f"combo-{uuid.uuid4().hex[:4]}",
                                            "display_name": "예약 · 규정 비서", "skills": [],
                                            "prompt": "당신은 사내 업무 비서입니다. 한국어로 간결하게 답합니다."})
    agent = r.json()["agent"]
    spec = agent["draft_spec"]
    spec["spec"]["tools"] = [t for t in spec["spec"].get("tools", []) if t["kind"] != "mcp_service"] + frag["tools"]
    spec["spec"]["knowledge"] = frag["knowledge"]
    spec["spec"]["instructions"]["text"] += "\n\n## 데이터 사용 규칙\n" + frag["instructions_hint"]
    v = c.put(f"/api/builder/agents/{agent['id']}/draft", json={"spec": spec}).json()["validation"]
    step("에이전트에 두 블록 붙이기", v["ok"], json.dumps(v.get("errors"), ensure_ascii=False)[:200])
    assert v["ok"] and publish_agent(c, agent["id"])
    out = chat(c, agent["id"], "재택근무는 주 몇 회까지 되는지 규정 근거와 함께 알려주고, 예약 건수가 가장 많은 여행지 3곳도 알려줘")
    ok = out.get("done", {}).get("status") == "completed"
    step("허브 대화", ok, (out.get("error") or {}).get("message", "") or out["text"][:150])
    names = trace_tools(c, out["done"]["trace_id"], agent["id"]) if ok and out["done"].get("trace_id") else []
    step("트레이스에 문서 검색 + 데이터 질문", any("search_documents" in n for n in names) and any("genie" in n for n in names),
         ",".join(sorted(set(names)))[:250])
    assert ok


# ── c) 품질 7단계 ──────────────────────────────────────────────────────────────────────────────────────
QA_AGENT = os.environ.get("AS_TEST_QA_AGENT", "")  # default: the newest agent from scenario a (shell SP owns its dataset)


def test_c_quality_loop(c):
    key = project(c)
    items = c.get(f"/api/builder/agents?project={key}").json()["items"]
    a = next(x for x in items if x["name"] == QA_AGENT) if QA_AGENT else \
        sorted((x for x in items if x["name"].startswith("skill-e2e-")), key=lambda x: x["created_at"])[-1]
    aid = a["id"]
    # a real disliked answer to work on (same hub path as users)
    out = chat(c, aid, "지난달 확정된 예약 건수는 몇 건인가요?")
    fb = c.post(f"/api/hub/agents/{aid}/feedback", json={"turn_id": out["turn"]["turn_id"], "value": False,
                                                         "comment": "확정 예약만 세야 하는데 기준을 안 밝힘"})
    step("0 허브 대화 + 싫어요", fb.status_code == 200, fb.text[:150])
    # 0 · re-publish once so the publish job grants the shell SP CAN_EDIT on the experiment (quality loop writes)
    r = c.post(f"/api/release/agents/{aid}/republish")
    j = wait(lambda: c.get(f"/api/core/jobs/{r.json()['job_run']}").json(), lambda j: j["state"] in ("succeeded", "failed"))
    step("다시 게시 (셸 실험 편집 권한 보정)", j["state"] == "succeeded", j.get("error") or "")
    time.sleep(35)  # runtime placement cache TTL — replaying right after a re-publish produced no answers once
    # 1 · tracing
    t = c.get(f"/api/quality/agents/{aid}/tracing").json()
    step("1 추적", bool(t.get("traced")), json.dumps({k: t.get(k) for k in ("traces_7d", "uc_location")}, ensure_ascii=False))
    # 2 · issue inbox (scan job)
    downs = c.get(f"/api/observe/agents/{aid}/traces?feedback=down").json()["items"]
    sc = c.post(f"/api/quality/agents/{aid}/issues/scan", json={"since_h": 720})
    iss = wait(lambda: c.get(f"/api/quality/agents/{aid}/issues").json(),
               lambda x: (x.get("last_scan") or {}).get("status") in ("applied", "failed"), limit_s=900)
    step("2 문제함 (분석 Job)", sc.status_code == 202 and (iss.get("last_scan") or {}).get("status") == "applied",
         f"싫어요 {len(downs)} · 문제 {len(iss.get('items') or [])}")
    target = fb.json().get("trace_id") if fb.status_code == 200 else (downs or [{}])[0].get("trace_id")
    assert target
    # 3 · expectation + dataset
    e = c.post(f"/api/quality/traces/{target}/expectations", json={
        "agent_id": aid, "add_to_dataset": True, "expected_facts": ["취소(cancelled)된 예약은 빼고 센다", "어떤 상태를 셌는지 밝힌다"]})
    step("3 정답 달기", e.status_code == 200, e.text[:200])
    ds = c.get(f"/api/quality/agents/{aid}/dataset").json()
    step("3 데이터셋", len(ds.get("rows") or []) >= 1, f"{ds.get('uc_name')} rows={len(ds.get('rows') or [])}")
    # 4 · scorers
    c.post(f"/api/quality/agents/{aid}/scorers/standard-set", json={"names": ["Safety"]})
    c.post(f"/api/quality/agents/{aid}/scorers", json={"name": "confirmed_only", "kind": "guidelines", "threshold": 0.5,
                                                       "guidelines": ["예약 건수를 셀 때 취소된 예약을 뺐는지, 어떤 상태를 셌는지 밝혀야 한다"]})
    names = [s["name"] for s in c.get(f"/api/quality/agents/{aid}/scorers").json()["items"]]
    step("4 스코어러", {"safety", "confirmed_only"} <= set(names), ",".join(names))

    # 6 · evaluation ×2 → compare → gate
    def run(label):
        r = c.post(f"/api/quality/agents/{aid}/evals", json={"version_label": label, "scorer_names": ["safety", "confirmed_only"],
                                                              "max_rows": 5})
        if r.status_code != 202:
            return {"status": f"HTTP {r.status_code}", "error": r.text[:200]}
        return wait(lambda: c.get(f"/api/quality/evals/{r.json()['eval_id']}").json(),
                    lambda e: e["status"] in ("succeeded", "failed"), limit_s=1800, every=10)

    e1 = run("scenario-a")
    step("6 평가 1", e1["status"] == "succeeded", json.dumps(e1.get("pass_rates") or e1.get("error"), ensure_ascii=False)[:200])
    e2 = run("scenario-b")
    step("6 평가 2", e2["status"] == "succeeded", json.dumps(e2.get("pass_rates") or e2.get("error"), ensure_ascii=False)[:200])
    if e1.get("id") and e2.get("id"):
        cmp_ = c.get(f"/api/quality/agents/{aid}/compare?a={e1['id']}&b={e2['id']}")
        step("비교", cmp_.status_code == 200, f"회귀 {len(cmp_.json().get('regressions') or [])} · 개선 {len(cmp_.json().get('fixes') or [])}")
    vid = c.get(f"/api/hub/agents/{aid}").json()["version_id"]
    g = c.get(f"/api/quality/agents/{aid}/gate?version_id={vid}").json()
    step("게이트", g.get("evaluated") is not None, f"evaluated={g.get('evaluated')} passed={g.get('passed')} {g.get('reason') or ''}")
    assert e1["status"] == "succeeded"
