"""T190K3 — 기존 코드 옮기기 3: 원래 기능표 · 옮기기 모델 · 바꿀 코드 차이 · 확인 뒤 저장 · 세션 · 기억 · 비밀 값 ·
평가 변환 미리보기 · 채점 방법 · 배포본 시험 실행 대안 (순수 함수 · 가짜 원천)."""

from __future__ import annotations

import asyncio
import json
import re
from types import SimpleNamespace

import pytest
import yaml

from backend.errors import Problem
from backend.modules import coding as C

SCH = "cat.agt_zz_test"

REPO = {
    "requirements.txt": "google-adk\nlanggraph\n",
    "cs_router/__init__.py": "from . import agent\n",
    "cs_router/agent.py": (
        "from google.adk.agents import LlmAgent\nfrom google.adk.tools import google_search\n"
        "from google.adk.code_executors import BuiltInCodeExecutor\nfrom .tools import lookup_order\n\n"
        "root_agent = LlmAgent(name='cs_router', model='gemini-2.5-flash', instruction='고객 문의',\n"
        "    tools=[lookup_order, google_search], code_executor=BuiltInCodeExecutor(),\n"
        "    before_model_callback=None)\n"),
    "cs_router/tools.py": ("import os\n\n\ndef lookup_order(order_id: str) -> dict:\n    \"\"\"Return the status.\"\"\"\n"
                           "    key = os.environ['CRM_API_KEY']\n    return {}\n"),
    "cs_router/runtime.py": ("import os\nfrom google.adk.runners import Runner\nfrom google.adk.sessions import InMemorySessionService\n"
                             "from google.adk.memory import InMemoryMemoryService\n"
                             "PROJECT = os.getenv('GOOGLE_CLOUD_PROJECT')\nREGION = os.environ.get('CRM_REGION')\n"
                             "session_service = InMemorySessionService()\nmemory_service = InMemoryMemoryService()\n"
                             "def live(q):\n    return q.run_live()\n"),
    "cs_router/.env.example": "CRM_API_KEY=\nGOOGLE_API_KEY=\nDATABRICKS_HOST=\n",
    "cs_router/tests/cs_router.evalset.json": json.dumps({"eval_cases": [
        {"eval_id": "one", "conversation": [
            {"user_content": {"parts": [{"text": "주문 2412-0087 어디쯤이에요?"}]},
             "final_response": {"parts": [{"text": "배송 중입니다"}]},
             "intermediate_data": {"tool_uses": [{"name": "lookup_order", "args": {"order_id": "2412-0087"}},
                                                 {"name": "google_search", "args": {"q": "x"}}]}}]},
        {"eval_id": "two", "conversation": [
            {"user_content": {"parts": [{"text": "환불돼요?"}]}, "final_response": {"parts": [{"text": "어떤 제품?"}]}},
            {"user_content": {"parts": [{"text": "냉장고요"}]}, "final_response": {"parts": [{"text": "30일"}]}}]}]},
        ensure_ascii=False),
    "faq_bot/graph.py": ("from langchain_openai import ChatOpenAI\nfrom langgraph.graph import StateGraph\n"
                         "from langgraph.checkpoint.memory import MemorySaver\n\nllm = ChatOpenAI(model='gpt-4o-mini')\n"
                         "builder = StateGraph(dict)\ngraph = builder.compile(checkpointer=MemorySaver())\n"),
    "Dockerfile": "FROM python:3.11\n",
}

GOOD = {"agent_py": "import mlflow\nfrom mlflow.pyfunc import ResponsesAgent\nclass A(ResponsesAgent):\n    pass\nAGENT = A()\n",
        "requirements": ["google-adk"], "changes": ["c"], "todo": [], "summary": "s", "instructions": "고객 문의",
        "test_questions": ["주문 어디?"]}


def agents():
    a = C.find_agents(REPO)
    evs = C.find_evals(REPO, a)
    for x in a:
        x["tools_found"] = C.tool_slots(REPO, x)
        x["evals"] = [{**e, "assigned": e["agent"] == x["id"]} for e in evs]
        x["runtime_found"] = C.runtime_found(REPO, x)
        x["features"] = C.features_of(REPO, x, x["tools_found"], x["evals"], x["runtime_found"])
    return {x["name"]: x for x in a}


# ── 원래 기능표 · 세션 · 기억 · 비밀 값 찾기 ───────────────────────────────────────────────────────
def test_runtime_found_session_memory_secrets():
    cs, faq = agents()["cs_router"], agents()["faq_bot"]
    rt = cs["runtime_found"]
    assert rt["session"]["name"] == "InMemorySessionService" and rt["session"]["durable"] is False
    assert rt["memory"]["name"] == "InMemoryMemoryService"
    sec = {s["name"]: s["suggest"] for s in rt["secrets"]}
    # 키 → 시크릿, 모델 · 클라우드 키 → 빼기, 일반 설정 → 나중에, Databricks 기본 변수 → 셈하지 않음
    assert sec == {"CRM_API_KEY": "secret", "GOOGLE_CLOUD_PROJECT": "drop", "CRM_REGION": "later", "GOOGLE_API_KEY": "drop"}
    assert faq["runtime_found"]["session"]["name"] == "MemorySaver" and faq["runtime_found"]["secrets"] == []


def test_feature_table_rows_states_and_no_vendor_names():
    cs = agents()["cs_router"]
    f = {r["id"]: r for r in cs["features"]}
    for k in ("model", "session", "memory", "function", "web_search", "code_exec", "callbacks", "eval", "secrets",
              "deploy", "voice"):
        assert k in f, k
    assert f["voice"]["state"] == "no" and f["voice"]["state_label"] == "아직 없음"
    assert f["session"]["stage"] == "Beta" and f["memory"]["state"] == "chg"
    assert f["eval"]["found"][0]["file"] == "cs_router/tests/cs_router.evalset.json"
    assert f["deploy"]["found"][0]["file"] == "Dockerfile"
    assert all(set(r) >= {"label", "here", "state", "how", "count", "found"} for r in cs["features"])
    # 화면 글자(기능 · 여기서)에 경쟁사 제품 이름 없음
    text = " ".join(f"{x[1]} {x[3]}" for x in C.FEATURES)
    assert not re.search(r"vertex|google|gemini|bigquery|openai|azure|aws", text, re.I)


def test_runtime_defaults_and_plan_text():
    cs = agents()["cs_router"]
    d = C.runtime_defaults(cs["runtime_found"], {"session": ["s1"], "memory": ["m1"], "rule_session": None},
                           ["example-custdb", "zz-test-keys"], "zz-test")
    assert d["session"] == {"mode": "memory", "store": "s1"}  # 메모리 세션 → 그대로 메모리
    assert d["memory"] == {"mode": "later", "store": "m1"}
    crm = next(s for s in d["secrets"] if s["name"] == "CRM_API_KEY")
    assert crm == {"name": "CRM_API_KEY", "action": "secret", "scope": "zz-test-keys", "key": "crm_api_key"}
    durable = C.runtime_defaults({"session": {"durable": True}}, {"session": ["s1"]}, [], "k")
    assert durable["session"]["mode"] == "managed"
    t = C.runtime_text({"session": {"mode": "managed"}, "memory": {"mode": "off"},
                        "secrets": [{"name": "CRM_API_KEY", "action": "secret"}, {"name": "GOOGLE_API_KEY", "action": "drop"},
                                    {"name": "X", "action": "later"}]})
    assert t.startswith("Runtime plan:") and "- session: managed" in t and "- drop GOOGLE_API_KEY" in t and " X" not in t
    msgs = C.build_messages(cs, REPO, f"{SCH}.gpt", runtime={"memory": {"mode": "managed"}})
    assert "Runtime plan:" in msgs[1]["content"] and "AGENT_MEMORY_STORE" in msgs[0]["content"]


def test_deploy_files_secret_resource_and_stores_are_valid_yaml():
    rt = {"session": {"mode": "managed", "store": "session-stores/zz-sessions"}, "memory": {"mode": "managed", "store": "zz-mem"},
          "secrets": [{"name": "CRM_API_KEY", "action": "secret", "scope": "zz-keys", "key": "crm_api_key"},
                      {"name": "GOOGLE_API_KEY", "action": "drop"}]}
    f = C.deploy_files("cs-router", "zz-test", SCH, "ADK", rt, f"{SCH}.gpt_5_5")
    app = yaml.safe_load(f["app.yaml"])
    env = {e["name"]: e for e in app["env"]}
    assert env["CRM_API_KEY"] == {"name": "CRM_API_KEY", "valueFrom": "crm-api-key"}
    assert env["AGENT_SESSION_STORE"]["value"] == "zz-sessions" and env["AGENT_MEMORY_STORE"]["value"] == "zz-mem"
    assert "GOOGLE_API_KEY" not in env
    b = yaml.safe_load(f["databricks.yml"])
    res = {r["name"]: r for r in b["resources"]["apps"]["agent_app"]["resources"]}
    assert res["crm-api-key"]["secret"] == {"scope": "zz-keys", "key": "crm_api_key", "permission": "READ"}
    assert "experiment" in res and f"{SCH}.gpt_5_5" in b["resources"]["apps"]["agent_app"]["description"]
    md = "\n".join(C.runtime_md(rt))
    assert "databricks secrets put-secret zz-keys crm_api_key" in md and "앱 서비스 주체" in md


def test_agentkit_req_and_pins_keep_extras():
    assert C.agentkit_req("langgraph", {"session": {"mode": "managed"}}) == "databricks-agentbricks[langgraph]"
    assert C.agentkit_req("openai-agents", {"memory": {"mode": "managed"}}) == "databricks-agentbricks[openai]"
    assert C.agentkit_req("adk", {"memory": {"mode": "managed"}}) == "databricks-agentbricks"
    assert C.agentkit_req("adk", {"session": {"mode": "managed"}}) is None  # 어댑터 없음 → 메모리 + 확인할 일
    assert C.agentkit_req("langgraph", {"session": {"mode": "memory"}}) is None
    r = C.merge_reqs(["databricks-agentbricks[langgraph]", "mlflow"], C.KNOWN_PINS)
    assert r == ["databricks-agentbricks[langgraph]==0.12.0", C.KNOWN_PINS["mlflow"]]


def test_spec_memory_and_runtime_todo():
    assert C.spec_memory({"session": {"mode": "managed"}, "memory": {"mode": "managed"}}) == {"session": True, "long_term": "per_user"}
    assert C.spec_memory({"memory": {"mode": "off"}}) == {"long_term": "off"}
    assert C.spec_memory({}) is None
    todo = C.runtime_todo({"session": {"mode": "later"}, "secrets": [{"name": "A_KEY", "action": "secret"},
                                                                       {"name": "B", "action": "later"}]})
    assert "세션을 어떻게 둘지 정하기 — 지금은 원래 코드 그대로" in todo and "A_KEY 를 어떻게 넣을지 정하기" in todo


def test_pick_model_only_project_services():
    assert C.pick_model(None, SCH) == f"{SCH}.llm"
    assert C.pick_model(f"{SCH}.gpt_5_5", SCH) == f"{SCH}.gpt_5_5"
    for bad in ("system.ai.claude", f"{SCH}x.llm", f"{SCH}.a.b"):
        with pytest.raises(Problem):
            C.pick_model(bad, SCH)


# ── 옮기기 (모델 둘 · 세션 · 평가 행 고르기 · 채점 방법) ──────────────────────────────────────────────
def test_convert_one_uses_llm_model_runtime_eval_pick_and_scorer():
    seen = []

    async def chat(token, model, messages):
        seen.append((model, messages[1]["content"]))
        return json.dumps(GOOD, ensure_ascii=False)

    cs = agents()["cs_router"]
    evs = [e for e in cs["evals"] if e["assigned"]]
    rid = evs[0]["rows"][0]["rid"]
    rt = {"session": {"mode": "memory"}, "memory": {"mode": "managed", "store": "zz-mem"},
          "secrets": [{"name": "CRM_API_KEY", "action": "secret", "scope": "zz-keys", "key": "crm_api_key"}]}
    plan = [{"slot": "google_search", "action": "replace", "kind": "mcp", "key": "system.ai.web_search"}]
    r = asyncio.run(C.convert_one("t", cs, REPO, f"{SCH}.gpt_5_5", "zz-test", SCH, chat=chat, plan=plan, evals=evs,
                                  llm_model=f"{SCH}.claude", runtime=rt, scorer={"match": "contains", "args": True},
                                  eval_pick=[rid]))
    assert seen[0][0] == f"{SCH}.claude" and "Runtime plan:" in seen[0][1]
    assert r["model"] == f"{SCH}.gpt_5_5" and r["llm_model"] == f"{SCH}.claude"
    assert "databricks-agentbricks==0.12.0" in r["files"]["requirements.txt"]
    assert len(r["files"]["eval/dataset.jsonl"].splitlines()) == 1  # 고른 행만
    assert "MATCH = 'contains'" in r["files"]["eval/scorers.py"] and "COMPARE_ARGS = True" in r["files"]["eval/scorers.py"]
    assert "AGENT_MEMORY_STORE" in r["files"]["app.yaml"] and "crm-api-key" in r["files"]["databricks.yml"]
    assert any("put-secret zz-keys crm_api_key" in x for x in r["todo"])
    d = {x["path"]: x for x in r["diffs"]}
    assert r["diffs"][0]["path"] == "agent.py" and d["agent.py"]["was"] == "cs_router/agent.py" and d["agent.py"]["kind"] == "changed"
    assert d["requirements.txt"]["was"] == "requirements.txt" and d["requirements.txt"]["add"] > 0
    assert d["cs_router/tools.py"]["kind"] == "same" and d["cs_router/__init__.py"]["kind"] == "changed"
    assert d["app.yaml"]["kind"] == "new" and all(ln.startswith("+") for ln in d["app.yaml"]["lines"])


def test_scorers_match_modes():
    want = [{"name": "lookup_order", "arguments": {"order_id": "1"}}, {"name": "web_search", "arguments": {}}]
    got = [("cs.lookup_order", {"order_id": "1"}), ("other", {}), ("mcp__web_search", {})]
    res = {}
    for m in ("order", "contains", "exact"):
        for args in (False, True):
            ns: dict = {}
            exec(compile(C.scorers_py({"match": m, "args": args}), "scorers.py", "exec"), ns)  # noqa: S102
            res[(m, args)] = (ns["match_calls"](got, want), ns["match_calls"](list(reversed(got)), want),
                              ns["match_calls"]([("lookup_order", {"order_id": "2"}), ("web_search", {})], want))
    assert res[("order", False)] == (True, False, True)
    assert res[("contains", False)] == (True, True, True)
    assert res[("exact", False)] == (False, False, True)
    assert res[("order", True)] == (True, False, False)  # 인자 값까지 비교
    assert C.scorers_py({"match": "weird"}).count("MATCH = 'order'") == 1


def test_eval_preview_rows_have_rid_turns_and_calls():
    cs = agents()["cs_router"]
    pv = C.eval_preview([e for e in cs["evals"] if e["assigned"]])
    rows = pv[0]["rows"]
    assert pv[0]["rows_total"] == 2 and rows[0]["rid"].endswith("#0") and rows[1]["turns"] == 2
    assert [t["name"] for t in rows[0]["expected_tool_calls"]] == ["lookup_order", "google_search"]


# ── 확인 뒤 저장 · 배포본 시험 실행 대안 ─────────────────────────────────────────────────────────────
def _task(**over):
    return {"t": 0, "by": "me@x.com", "project": "zz-test", "model": f"{SCH}.llm", "state": "done", "source": "/Users/me/src",
            "items": [{"id": "a", "name": "a", "state": "done", "slug": "a", "files": {"agent.py": "x"}, **over},
                      {"id": "b", "name": "b", "state": "failed"}]}


def test_review_gates_save_zip_git(monkeypatch):
    x = SimpleNamespace(email="me@x.com", caller=SimpleNamespace(user_token="t"))
    monkeypatch.setattr(C, "_host", lambda: "https://h")
    C._TASKS["k3t"] = _task()
    with pytest.raises(Problem) as e:
        asyncio.run(C.migrate_save(C.SaveIn(task_id="k3t"), x))
    assert e.value.code == "MIGRATE_NOT_REVIEWED"
    with pytest.raises(Problem) as e:
        asyncio.run(C.migrate_zip("k3t", x))
    assert e.value.code == "MIGRATE_NOT_REVIEWED"
    with pytest.raises(Problem):
        asyncio.run(C.migrate_review("k3t", C.ReviewIn(agent_ids=["b"]), x))  # 실패한 것은 확인 못 함
    v = asyncio.run(C.migrate_review("k3t", C.ReviewIn(agent_ids=["a", "b"]), x))
    assert next(i for i in v["items"] if i["id"] == "a")["reviewed"] is True
    assert [i["id"] for i in C.reviewed_items(C._TASKS["k3t"])] == ["a"]
    assert asyncio.run(C.migrate_zip("k3t", x)).media_type == "application/zip"
    C._TASKS["k3t"]["items"][0]["saved"] = "/Users/me/out/a"
    with pytest.raises(Problem) as e:
        asyncio.run(C.migrate_review("k3t", C.ReviewIn(agent_ids=["a"], ok=False), x))
    assert e.value.code == "MIGRATE_SAVED"
    C._TASKS.pop("k3t", None)


def test_blocked_test_run_offers_local_cli_and_spec_preview():
    alt = C.test_alternatives("/Users/me/out/cs-router", "cs-router", ["주문 어디?"], "mlflow==3.18.1\n")
    assert alt["local"][0] == "databricks workspace export-dir /Users/me/out/cs-router ./cs-router"
    assert 'python smoke_test.py --q "주문 어디?"' in alt["local"]
    assert alt["cli"][-1] == "databricks jobs submit --json @smoke_run.json"
    assert alt["run_json"]["tasks"][0]["spark_python_task"]["python_file"] == "/Users/me/out/cs-router/smoke_test.py"
    assert "구성 탭" in alt["preview"] and "대신" not in C.SCOPE_HINT.split("—")[0]


def test_convert_body_accepts_k3_fields():
    b = C.ConvertIn(scan_id="s", agent_ids=["a"], model=f"{SCH}.claude", agent_model=f"{SCH}.gpt",
                    eval_rows={"a": ["f#0"]}, scorer={"match": "exact"},
                    runtime={"a": {"session": {"mode": "managed", "store": "session-stores/zz-s"},
                                   "secrets": [{"name": "CRM_API_KEY", "action": "secret", "scope": "k", "key": "v"}]}})
    assert b.runtime["a"].model_dump(exclude_none=True)["session"] == {"mode": "managed", "store": "session-stores/zz-s"}
    with pytest.raises(Exception):
        C.ConvertIn(scan_id="s", agent_ids=["a"], runtime={"a": {"secrets": [{"name": "lower", "action": "secret"}]}})


# ── 흐름 → 코드 스캐폴드에 얹기 (트랙 J 요청 · 스캐폴드 Job 의 새 단계) ─────────────────────────────────
def _scaffold_main():
    import importlib.util
    from pathlib import Path

    p = Path(__file__).resolve().parents[3] / "jobs" / "authoring_scaffold" / "main.py"
    spec = importlib.util.spec_from_file_location("as_scaffold_main_k3", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_scaffold_job_flow_overlay_on_real_template(tmp_path):
    import os
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    from agent_spec.workflow import Workflow
    from backend.modules.workflows import langgraph_io, patterns

    ab = shutil.which("agentbricks") or str(Path(sys.executable).parent / "agentbricks")
    if not os.path.exists(ab):
        pytest.skip("agentbricks CLI not installed")
    M = _scaffold_main()
    d = tmp_path / "t-flow"
    r = subprocess.run([ab, "-o", "json", "init", "--framework", "langgraph", "--server", "agentbricks", "--name", "t-flow",
                        "--disable-chat-app", "--session-store", "t-flow-sessions", "--memory-store", "t-flow-memory", str(d)],
                       env=dict(os.environ, AGENTBRICKS_DISABLE_AGENT_HINT="1"), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    M.inject.wire(str(d), {"project_key": "zz-test", "agent_id": "a-1", "name": "t-flow", "framework": "langgraph",
                           "platform": {"model": f"{SCH}.llm", "instructions": "규정", "skills": [], "knowledge": [],
                                        "require_approval": [], "limits": {"max_steps": 25}}})
    flow = Workflow.model_validate(patterns.build("sequential", [{"source": "genie", "ref": "genie://sp", "name": "숙박"}]))
    ff = langgraph_io.project_files(flow, langgraph_io.export_code(flow, agent_name="t-flow"), agent_name="t-flow")
    done = M.flow_overlay(str(d), ff)
    assert len(done) == 4
    src = (d / "agent" / "agent.py").read_text()
    assert "return create_flow_graph(checkpointer=checkpointer())" in src
    for rel in ("agent/agent.py", "agent/flow_graph.py"):
        compile((d / rel).read_text(), rel, "exec")
    assert M.flow_overlay(str(d), ff) == []  # 두 번째는 변경 없음
    with pytest.raises(M.StepError):
        M.flow_overlay(str(tmp_path / "none"), ff)


def test_module_names_become_real_packages():
    # T190K3 실측: LLM 이 databricks-agentkit(모듈 이름)을 적어 서버리스 pip 가 실패 → 실제 패키지 한 줄로 합침
    r = C.merge_reqs(["databricks-agentbricks[langgraph]", "databricks-agentkit", "mlflow"], C.KNOWN_PINS)
    assert r == ["databricks-agentbricks[langgraph]==0.12.0", C.KNOWN_PINS["mlflow"]]
    assert C.merge_reqs(["databricks_agentkit>=0.1"], C.KNOWN_PINS) == ["databricks-agentbricks==0.12.0"]
    m = C.friendly_run_error("Run failed with error message\n Library installation failed: Library installation attempted")
    assert m.startswith("의존성 설치 실패") and "(Library installation failed" in m
