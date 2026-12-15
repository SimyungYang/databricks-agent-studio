"""Real API tests against the deployed apps (no mocks). Uses the CLI user's OAuth token — never printed.

  DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python -m pytest tests/test_api.py -s [-k runtime|shell]

Env: AS_TEST_AGENT_ID (placed agent on rt-std-a), AS_TEST_AGENT_ID_2 (second agent for the concurrency test),
AS_SHELL_URL / AS_RUNTIME_URL override the default app URLs.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
import uuid

import httpx
import pytest

PROFILE = os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT")
CLI = "databricks"
RUNTIME = os.environ.get("AS_RUNTIME_URL", "https://agent-bricks-agent-studio-rt-<workspace-id>.aws.databricksapps.com")
SHELL = os.environ.get("AS_SHELL_URL", "https://agent-studio-shell-<workspace-id>.aws.databricksapps.com")
AGENT = os.environ.get("AS_TEST_AGENT_ID", "")
AGENT2 = os.environ.get("AS_TEST_AGENT_ID_2", "")
AGENT_HITL = os.environ.get("AS_TEST_AGENT_ID_HITL", "")  # genie_ask with approval: ask

pytestmark = pytest.mark.skipif(os.environ.get("AS_SKIP_API") == "1", reason="AS_SKIP_API=1")


@pytest.fixture(scope="session")
def token() -> str:
    out = subprocess.run([CLI, "auth", "token", "-p", PROFILE], capture_output=True, text=True, check=True).stdout
    return json.loads(out)["access_token"]


def H(tok: str) -> dict:
    return {"Authorization": f"Bearer {tok}"}


def invoke(tok: str, agent_ref: str, text: str, session: str | None = None, timeout: float = 400) -> httpx.Response:
    return httpx.post(f"{RUNTIME}/api/invocations", headers=H(tok), timeout=timeout,
                      json={"id": str(uuid.uuid4()), "session_id": session or str(uuid.uuid4()),
                            "input": {"agent_ref": agent_ref, "messages": [{"role": "user", "content": text}]}})


# ── runtime ─────────────────────────────────────────────────────────────────────
def test_runtime_whoami_receives_user_identity(token):
    r = httpx.get(f"{RUNTIME}/whoami", headers=H(token), timeout=60)
    assert r.status_code == 200
    d = r.json()
    assert d["has_user_token"] is True and d["user_name"] == d["email"]


def test_runtime_rejects_unplaced_agent(token):
    r = invoke(token, "00000000-0000-0000-0000-000000000000@0.1.0", "hi", timeout=60)
    assert r.status_code == 404 and r.json()["error"]["code"] == "AGENT_NOT_PLACED"


def test_runtime_rejects_missing_messages(token):
    r = httpx.post(f"{RUNTIME}/api/invocations", headers=H(token), timeout=60,
                   json={"id": str(uuid.uuid4()), "session_id": "x", "input": {"agent_ref": AGENT or "a"}})
    assert r.status_code == 400


@pytest.mark.skipif(not AGENT, reason="AS_TEST_AGENT_ID not set")
def test_runtime_invoke_feedback_same_trace(token):
    r = invoke(token, AGENT, "samples.wanderbricks 의 reviews 테이블 평균 평점(rating)을 소수 둘째 자리까지 알려줘")
    assert r.status_code == 200, r.text[:500]
    out = r.json()["output"]
    assert out["status"] == "completed" and out["trace_id"] and out["answer"]
    print("answer:", out["answer"][:300])
    f = httpx.post(f"{RUNTIME}/feedback", headers=H(token), timeout=120,
                   json={"trace_id": out["trace_id"], "value": True, "comment": "api test"})
    assert f.status_code == 200, f.text[:300]
    assert f.json()["ok"] is True
    # the assessment is on the same trace
    import mlflow

    mlflow.set_tracking_uri(f"databricks://{PROFILE}")
    for _ in range(12):
        t = mlflow.get_trace(out["trace_id"])
        names = [a.name for a in (t.info.assessments or [])] if t else []
        if "user_feedback" in names:
            break
        time.sleep(5)
    assert "user_feedback" in names


@pytest.mark.skipif(not (AGENT and AGENT2), reason="two placed agents needed")
def test_runtime_concurrent_specs_trace_separation(token):
    """POC-22 regression: ≥10 concurrent turns over two agent_refs → each trace in its own agent experiment."""
    import mlflow

    async def one(i: int) -> dict:
        ref = AGENT if i % 2 == 0 else AGENT2
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{RUNTIME}/api/invocations", headers=H(token), json={
                "id": str(uuid.uuid4()), "session_id": f"conc-{i}-{uuid.uuid4()}",
                "input": {"agent_ref": ref, "messages": [{"role": "user", "content": "인사만 짧게 해줘. 도구는 쓰지 마."}]}})
            return {"ref": ref, "status": r.status_code, "trace_id": (r.json().get("output") or {}).get("trace_id")}

    async def run():
        return await asyncio.gather(*(one(i) for i in range(10)))

    results = asyncio.run(run())
    assert all(r["status"] == 200 and r["trace_id"] for r in results), results
    mlflow.set_tracking_uri(f"databricks://{PROFILE}")
    time.sleep(10)
    by_agent: dict[str, set] = {}
    for r in results:
        t = None
        for _ in range(12):
            t = mlflow.get_trace(r["trace_id"])
            if t:
                break
            time.sleep(5)
        assert t is not None, r
        assert t.info.tags.get("agent_studio.agent_id") == r["ref"].split("@")[0]
        by_agent.setdefault(r["ref"], set()).add(t.info.experiment_id)
    assert len(by_agent) == 2 and all(len(v) == 1 for v in by_agent.values())
    exps = [next(iter(v)) for v in by_agent.values()]
    assert exps[0] != exps[1]


def _resume(tok, agent_ref, session, decision):
    return httpx.post(f"{RUNTIME}/api/invocations", headers=H(tok), timeout=240, json={
        "id": str(uuid.uuid4()), "session_id": session,
        "input": {"agent_ref": agent_ref, "resume": {"decisions": [decision]}}})


@pytest.mark.skipif(not AGENT_HITL, reason="AS_TEST_AGENT_ID_HITL not set")
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_runtime_obo_tool_approval_resume(token, decision):
    """auth=user tool + approval → interrupted → same session, new id, fresh user token → approve runs the tool,
    reject does not (coordinator request after POC-10, which only covered auth=app)."""
    session = f"hitl-{decision}-{uuid.uuid4()}"
    r = invoke(token, AGENT_HITL, "samples.wanderbricks 의 bookings 테이블 전체 건수를 genie 로 확인해줘", session=session)
    assert r.status_code == 200, r.text[:500]
    out = r.json()["output"]
    assert out["status"] == "interrupted", out
    req = out["interrupts"][0]["value"]["action_requests"][0]
    assert req["name"] == "genie_ask"
    d = {"type": "approve"} if decision == "approve" else {"type": "reject", "message": "테스트에서 거절"}
    r2 = _resume(token, AGENT_HITL, session, d)
    assert r2.status_code == 200, r2.text[:500]
    out2 = r2.json()["output"]
    genie = [m for m in out2["output"] if isinstance(m, dict) and m.get("type") == "tool" and m.get("name") == "genie_ask"]
    print(decision, out2["status"], "genie_ask results:", [str(m.get("content"))[:160] for m in genie])
    assert genie, out2
    first = str(genie[0].get("content"))
    if decision == "approve":
        # the gated tool really ran with the resumed request's user token; the model may ask again
        # (another genie_ask → a new interrupt), so the outer turn can be completed or interrupted
        assert "rejected" not in first.lower() and out2["status"] in ("completed", "interrupted")
    else:
        assert "rejected" in first.lower() and "테스트에서 거절" in first and out2["status"] == "completed"


# ── shell ───────────────────────────────────────────────────────────────────────
def shell_get(tok, path, **kw):
    return httpx.get(f"{SHELL}{path}", headers=H(tok), timeout=60, **kw)


@pytest.mark.skipif(os.environ.get("AS_TEST_SHELL") != "1", reason="AS_TEST_SHELL=1 after the shell is deployed")
class TestShell:
    def test_health(self, token):
        r = shell_get(token, "/api/core/health")
        assert r.status_code == 200 and r.json()["ok"] is True

    def test_me(self, token):
        r = shell_get(token, "/api/core/me")
        assert r.status_code == 200
        d = r.json()
        assert "@" in d["email"] and isinstance(d["projects"], list) and "is_admin" in d

    def test_templates_and_skills(self, token):
        t = shell_get(token, "/api/builder/templates").json()["items"]
        assert any(x["id"] == "business-data-assistant" for x in t)
        s = shell_get(token, "/api/builder/skills").json()["items"]
        assert any(x["name"] == "cite-and-clarify" for x in s)

    def test_project_validation_error_is_problem_json(self, token):
        r = httpx.post(f"{SHELL}/api/console/projects", headers=H(token), timeout=60,
                       json={"key": "BAD KEY", "name": "x", "purpose": "y"})
        assert r.status_code == 400 and r.headers["content-type"].startswith("application/problem+json")
        assert r.json()["code"] == "INVALID_KEY"

    def test_hub_agents_lists_only_accessible(self, token):
        r = shell_get(token, "/api/hub/agents")
        assert r.status_code == 200 and isinstance(r.json()["items"], list)

    def test_spa_routes_serve_index(self, token):
        for p in ("/hub", "/build", "/skills", "/data", "/console"):
            r = shell_get(token, p)
            assert r.status_code == 200 and "<div id=\"root\">" in r.text


@pytest.mark.skipif(os.environ.get("AS_TEST_SHELL") != "1", reason="AS_TEST_SHELL=1 after the shell is deployed")
class TestShellMenus:
    """Integrator menus on the deployed shell — Databricks-native calls with the caller's token."""

    def test_menu_endpoints_status_and_shape(self, token):
        for path in ("/api/model/services", "/api/model/catalog", "/api/instructions/prompts", "/api/approvals/pending",
                     "/api/approvals/policies", "/api/release/deployments", "/api/subagents/candidates",
                     "/api/subagents/links", "/api/policy/tiers", "/api/ops/audit", "/api/hub/me/turns"):
            r = shell_get(token, path)
            assert r.status_code == 200 and isinstance(r.json()["items"], list), (path, r.status_code, r.text[:200])

    def test_runtime_status_reaches_runtime_with_user_identity(self, token):
        d = shell_get(token, "/api/runtime/status").json()
        assert d["health"]["ok"] is True and d["health"]["identity_forwarded"] is True and d["placements"]

    def test_model_test_calls_project_model_service(self, token):
        svc = shell_get(token, "/api/model/services").json()["items"]
        assert svc
        r = httpx.post(f"{SHELL}/api/model/test", headers=H(token), timeout=120,
                       json={"project_key": svc[0]["project_key"], "prompt": "숫자 1만 답하세요", "max_tokens": 32})
        assert r.status_code == 200 and r.json()["text"] and r.json()["usage"]["total_tokens"] > 0

    def test_costs_from_ai_gateway_usage(self, token):
        r = httpx.get(f"{SHELL}/api/ops/costs?days=7", headers=H(token), timeout=180)
        assert r.status_code == 200, r.text[:300]
        d = r.json()
        assert d["source"] == "system.ai_gateway.usage" and isinstance(d["items"], list)

    def test_access_view(self, token):
        me = shell_get(token, "/api/core/me").json()
        key = next(p["key"] for p in me["projects"] if p["status"] == "active")
        d = shell_get(token, f"/api/policy/projects/{key}/access").json()
        assert d["groups"] and d["grants"]


# ── shell: integrator menus (모델 · 지침 · 하네스 프로필 · 사람 승인 · 실행 서버 · 게시 · 배포 · 하위 에이전트 · 정책 · 권한 · 비용 · 감사)
def menu_project(c: httpx.Client) -> str:
    """AS_TEST_PROJECT or the caller's first active project on the deployed shell."""
    return os.environ.get("AS_TEST_PROJECT") or next(
        p["key"] for p in c.get("/api/core/me").json()["projects"] if p["status"] == "active")


def test_shell_menu_reads(token):
    c = httpx.Client(base_url=SHELL, headers=H(token), timeout=180)
    for path, key in (("/api/model/services", "items"), ("/api/model/catalog", "items"), ("/api/instructions/prompts", "items"),
                      ("/api/builder/harness-profiles", "items"), ("/api/approvals/pending", "items"),
                      ("/api/approvals/policies", "items"), ("/api/runtime/dedicated-requests", "items"),
                      ("/api/release/deployments", "items"), ("/api/subagents/candidates", "items"),
                      ("/api/subagents/links", "items"), ("/api/policy/tiers", "items"), ("/api/ops/audit", "items"),
                      ("/api/ops/costs?days=7", "items"), ("/api/ops/billing?days=30", "items"),
                      ("/api/ops/workspace-audit?days=1", "items")):
        r = c.get(path)
        assert r.status_code == 200, (path, r.status_code, r.text[:300])
        assert isinstance(r.json()[key], list), path
    st = c.get("/api/runtime/status").json()
    assert st["health"]["ok"] and st["instance"]["readable"] and st["instance"]["app_state"] == "RUNNING", st
    dep = c.get("/api/release/jobs").json()
    assert {j["role"] for j in dep["jobs"] if j["role"]} == {"과제 준비", "에이전트 게시"}
    assert all(j["runs"] for j in dep["jobs"] if j["role"]), "app SP must read run history of platform jobs"
    acc = c.get(f"/api/policy/projects/{menu_project(c)}/access").json()
    assert acc["groups"] and acc["grants"]
    assert c.get("/api/ops/billing?days=30").json()["items"], "platform apps/jobs should have DBU usage"


def test_shell_model_test_and_limits_job(token):
    c = httpx.Client(base_url=SHELL, headers=H(token), timeout=180)
    key = menu_project(c)
    r = c.post("/api/model/test", json={"project_key": key, "prompt": "한 단어로: 안녕", "max_tokens": 32})
    assert r.status_code == 200 and r.json()["text"], r.text[:300]
    lim = {"limits": [{"scope": "user_default", "period": "minute", "requests": 120},
                      {"scope": "service", "period": "minute", "tokens": 2000000}]}
    r = c.put(f"/api/model/services/{key}/limits", json=lim)
    assert r.status_code == 202, r.text[:300]
    jr = r.json()["job_run"]
    for _ in range(100):
        j = c.get(f"/api/core/jobs/{jr}").json()
        if j["state"] in ("succeeded", "failed"):
            break
        time.sleep(5)
    assert j["state"] == "succeeded", j
    svc = next(s for s in c.get("/api/model/services").json()["items"] if s["project_key"] == key)
    assert {(l["scope"], l["requests"], l["tokens"]) for l in svc["limits"]} == {("user_default", 120, None), ("service", None, 2000000)}


# ── shell: 작성 방식 3종 — 허브 목록 · 대화 · 의견이 같은 경로인가 ─────────────────────────────────────
CODE_APP = os.environ.get("AS_TEST_CODE_APP", "agent-bricks-poc-mode-code")


def chat_sse(c: httpx.Client, agent_id: str, text: str, session: str | None = None) -> dict:
    out = {"text": "", "events": []}
    with c.stream("POST", f"/api/hub/agents/{agent_id}/chat", json={"message": text, "session_id": session},
                  timeout=600) as r:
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


def test_shell_code_agent_import_chat_feedback(token):
    c = httpx.Client(base_url=SHELL, headers=H(token), timeout=180)
    key = menu_project(c)
    mine = [a for a in c.get(f"/api/builder/agents?project={key}").json()["items"] if a["name"] == "leave-code"]
    if mine:
        agent_id = mine[0]["id"]
    else:
        r = c.post("/api/builder/agents/import-code", json={"project_key": key, "app_name": CODE_APP, "name": "leave-code",
                                                            "display_name": "규정 비서 (코드)", "framework": "openai-agents"})
        assert r.status_code == 201, r.text[:400]
        agent_id = r.json()["agent_id"]
        print("checks", json.dumps(r.json()["checks"], ensure_ascii=False))
    card = next(a for a in c.get(f"/api/hub/agents?project={key}").json()["items"] if a["id"] == agent_id)
    assert card["runtime"] == "code-app" and card["authoring_mode"] == "code"
    out = chat_sse(c, agent_id, "입사 3년차 연차는 며칠인가요?")
    assert out["done"]["status"] == "completed" and "16" in out["text"], out
    fb = c.post(f"/api/hub/agents/{agent_id}/feedback", json={"turn_id": out["turn"]["turn_id"], "value": True})
    print("trace", out["done"]["trace_id"], "feedback", fb.status_code, fb.text[:200])
    # the trace link needs the shell SP to read the app's experiment (import checklist) — without it: 409, no trace
    assert (fb.status_code == 200) if out["done"]["trace_id"] else (fb.status_code == 409)


def _wait_job(c: httpx.Client, jr: str, limit_s: int = 600) -> dict:
    t = time.time()
    while time.time() - t < limit_s:
        j = c.get(f"/api/core/jobs/{jr}").json()
        if j["state"] in ("succeeded", "failed"):
            return j
        time.sleep(5)
    return j


def test_shell_skill_agent_on_omnigent_publish_chat_feedback(token):
    """스킬 기반 + 코딩 에이전트 세션(통과형) — 만들기 → 게시 → 허브 대화 → 의견, 다른 방식과 같은 경로."""
    c = httpx.Client(base_url=SHELL, headers=H(token), timeout=180)
    key = menu_project(c)
    mine = [a for a in c.get(f"/api/builder/agents?project={key}").json()["items"] if a["name"] == "omni-skill"]
    if mine:
        agent_id = mine[0]["id"]
    else:
        skills = c.get(f"/api/skills/catalog?project={key}").json()["items"]
        ref = next(s["ref"] for s in skills if s["name"] == "cite-and-clarify")
        r = c.post("/api/builder/agents", json={"project_key": key, "template_id": "business-data-assistant", "name": "omni-skill",
                                                "display_name": "스킬 비서 (코딩 세션)", "skills": [ref], "authoring_mode": "skill",
                                                "location": "omnigent", "prompt": "너는 업무 비서다. 한국어로 짧게 답한다. 답할 때 스킬 절차를 따른다."})
        assert r.status_code == 201 and r.json()["validation"]["ok"], r.text[:400]
        agent_id = r.json()["agent"]["id"]
    sw = c.post(f"/api/builder/agents/{agent_id}/switch-location", json={"location": "omnigent"})  # current rules (auth app)
    assert sw.status_code == 200 and sw.json()["validation"]["ok"], sw.text[:300]
    v = c.post(f"/api/builder/agents/{agent_id}/versions").json()["version"]
    pub = c.post(f"/api/builder/agents/{agent_id}/publish", json={"version_id": v["id"]})
    assert pub.status_code == 202, pub.text[:300]
    assert _wait_job(c, pub.json()["job_run"])["state"] == "succeeded"
    time.sleep(35)  # runtime placement cache TTL 30 s
    card = next(a for a in c.get(f"/api/hub/agents?project={key}").json()["items"] if a["id"] == agent_id)
    assert card["authoring_mode"] == "skill"
    out = chat_sse(c, agent_id, "근거를 밝혀 답하는 방법을 한 문장으로 설명해 주세요.")
    print("omnigent answer:", out["text"][:200], out.get("done"))
    assert out["done"]["status"] == "completed" and out["done"]["trace_id"] and out["text"], out
    fb = c.post(f"/api/hub/agents/{agent_id}/feedback", json={"turn_id": out["turn"]["turn_id"], "value": True})
    assert fb.status_code == 200, fb.text[:300]
