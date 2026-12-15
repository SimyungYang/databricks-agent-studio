"""T190K2 — 기존 코드 옮기기 2: 도구 교체 · 평가 세트 변환 · 시험 실행 본문 · 결과 받기 · 초안 이름 (순수 함수 · 가짜 원천)."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile

from backend.modules import coding as C

SCH = "cat.agt_zz_test"

REPO = {
    "cs_router/agent.py": (
        "from google.adk.agents import LlmAgent\nfrom google.adk.tools import google_search\n"
        "from google.adk.code_executors import BuiltInCodeExecutor\nfrom .tools import lookup_order, refund_policy\n\n"
        "root_agent = LlmAgent(name='cs_router', model='gemini-2.5-flash', instruction='고객 문의',\n"
        "    tools=[lookup_order, refund_policy, google_search], code_executor=BuiltInCodeExecutor())\n"),
    "cs_router/tools.py": ("def lookup_order(order_id: str) -> dict:\n    \"\"\"Return the status of an order.\"\"\"\n"
                           "    return {}\n\n\ndef refund_policy(product: str) -> str:\n    return ''\n"),
    "cs_router/tests/cs_router.evalset.json": json.dumps({"eval_set_id": "cs", "eval_cases": [
        {"eval_id": "one", "conversation": [
            {"user_content": {"role": "user", "parts": [{"text": "주문 2412-0087 어디쯤이에요?"}]},
             "final_response": {"role": "model", "parts": [{"text": "배송 중입니다"}]},
             "intermediate_data": {"tool_uses": [{"name": "lookup_order", "args": {"order_id": "2412-0087"}}]}}]},
        {"eval_id": "two", "conversation": [
            {"user_content": {"parts": [{"text": "환불돼요?"}]}, "final_response": {"parts": [{"text": "어떤 제품인가요?"}]}},
            {"user_content": {"parts": [{"text": "냉장고요"}]}, "final_response": {"parts": [{"text": "30일 안이면 됩니다"}]},
             "intermediate_data": {"tool_uses": [{"name": "refund_policy", "args": {"product": "냉장고"}},
                                                 {"name": "google_search", "args": {"q": "x"}}]}}]}]}, ensure_ascii=False),
    "faq_bot/graph.py": ("from langchain_openai import ChatOpenAI\nfrom langchain_core.tools import tool\n"
                         "from langgraph.graph import StateGraph\n\n@tool\ndef faq_lookup(q: str) -> str:\n"
                         "    \"\"\"Find an FAQ answer.\"\"\"\n    return ''\n\nllm = ChatOpenAI(model='gpt-4o-mini').bind_tools([faq_lookup])\n"
                         "graph = StateGraph(dict)\n"),
    "eval/faq_bot.jsonl": '{"question": "연차는 며칠?", "answer": "15일"}\n{"query": "병가?", "reference": "연 60일"}\n',
    "evals/shared.csv": "question,expected_response\n회사 주소?,서울\n",
    "package.json": "{}",
}

ITEMS = [
    {"kind": "mcp", "key": "system.ai.web_search", "name": "web_search", "kind_label": "MCP 서버", "description": "Web search",
     "source": "managed", "spec": {"kind": "mcp_service", "id": "web_search", "service": "system.ai.web_search", "include_tools": []}},
    {"kind": "mcp", "key": "system.ai.sandbox", "name": "sandbox", "kind_label": "MCP 서버", "description": "Run python code",
     "source": "managed", "spec": {"kind": "mcp_service", "id": "sandbox", "service": "system.ai.sandbox", "include_tools": []}},
    {"kind": "fn", "key": f"{SCH}.lookup_order", "name": "lookup_order", "kind_label": "UC 함수", "description": "",
     "spec": {"kind": "uc_function", "id": "lookup_order", "function": f"{SCH}.lookup_order"}},
    {"kind": "http", "key": "conn", "name": "conn", "spec": None},
]


def agents():
    return C.find_agents(REPO)


# ── 도구 교체 ─────────────────────────────────────────────────────────────────────────────────
def test_tool_slots_vendor_and_function_tools():
    cs, faq = agents()
    s = {x["slot"]: x for x in C.tool_slots(REPO, cs)}
    assert s["google_search"]["category"] == "web_search" and s["google_search"]["default"] == "later"
    assert s["BuiltInCodeExecutor"]["category"] == "code_exec"
    assert s["lookup_order"]["kind"] == "function" and s["lookup_order"]["file"] == "cs_router/tools.py"
    assert s["lookup_order"]["desc"] == "Return the status of an order." and s["lookup_order"]["default"] == "keep"
    assert "LlmAgent" not in s and "refund_policy" in s
    f = {x["slot"]: x for x in C.tool_slots(REPO, faq)}
    assert set(f) == {"faq_lookup"}  # @tool 함수 · bind_tools 목록, 같은 이름은 한 번


def test_tool_options_suggest_and_default():
    s = {x["slot"]: x for x in C.tool_slots(REPO, agents()[0])}
    o = C.tool_options(s["google_search"], ITEMS)
    assert o["suggested"] == "system.ai.web_search"
    assert o["choice"] == {"action": "replace", "kind": "mcp", "key": "system.ai.web_search", "name": "web_search"}
    assert all(x["kind"] in ("fn", "mcp") for x in o["options"])  # HTTP 연결(spec 없음)은 후보 아님
    assert C.tool_options(s["BuiltInCodeExecutor"], ITEMS)["suggested"] == "system.ai.sandbox"
    f = C.tool_options(s["lookup_order"], ITEMS)
    assert f["suggested"] == f"{SCH}.lookup_order" and f["choice"] == {"action": "keep"}  # 함수는 추천만, 기본 그대로
    assert C.tool_options(s["refund_policy"], [])["choice"] == {"action": "keep"}


def test_plan_text_in_prompt():
    plan = [{"slot": "google_search", "action": "replace", "kind": "mcp", "key": "system.ai.web_search"},
            {"slot": "lookup_order", "action": "replace", "kind": "fn", "key": f"{SCH}.lookup_order"},
            {"slot": "BuiltInCodeExecutor", "action": "later"}, {"slot": "x", "action": "bogus"}]
    t = C.plan_text(plan)
    assert "google_search: replace with MCP service system.ai.web_search" in t
    assert f"lookup_order: replace with Unity Catalog function {SCH}.lookup_order" in t
    assert "BuiltInCodeExecutor: later" in t and "- x:" not in t
    m = C.build_messages(agents()[0], REPO, f"{SCH}.llm", plan=plan)
    assert "Tool plan:" in m[1]["content"] and "ai-gateway/mcp-services" in m[0]["content"]
    assert C.plan_text(None) == ""


# ── 평가 세트 ─────────────────────────────────────────────────────────────────────────────────
def test_parse_eval_formats():
    fmt, rows = C.parse_eval("cs_router/tests/cs_router.evalset.json", REPO["cs_router/tests/cs_router.evalset.json"])
    assert fmt == "adk-evalset" and len(rows) == 2
    assert rows[0]["expected_tool_calls"] == [{"name": "lookup_order", "arguments": {"order_id": "2412-0087"}}]
    assert rows[1]["question"] == "냉장고요" and [h["role"] for h in rows[1]["history"]] == ["user", "assistant"]
    fmt, rows = C.parse_eval("x.test.json", json.dumps([{"query": "q", "reference": "r",
                                                         "expected_tool_use": [{"tool_name": "t", "tool_input": {"a": 1}}]}]))
    assert fmt == "adk-test" and rows[0]["expected_tool_calls"] == [{"name": "t", "arguments": {"a": 1}}]
    fmt, rows = C.parse_eval("e.jsonl", REPO["eval/faq_bot.jsonl"])
    assert [r["expected_response"] for r in rows] == ["15일", "연 60일"]
    fmt, rows = C.parse_eval("e.json", json.dumps([{"inputs": {"input": [{"role": "user", "content": "a"},
                                                                         {"role": "assistant", "content": "b"},
                                                                         {"role": "user", "content": "c"}]},
                                                    "expectations": {"expected_response": "d"}}]))
    assert fmt == "mlflow" and rows[0]["question"] == "c" and len(rows[0]["history"]) == 2
    assert C.parse_eval("e.csv", REPO["evals/shared.csv"])[1][0]["question"] == "회사 주소?"
    assert C.parse_eval("bad.json", "{not json") == ("", [])


def test_find_evals_assigns_agents():
    cs, faq = agents()
    ev = {e["path"]: e for e in C.find_evals(REPO, [cs, faq])}
    assert ev["cs_router/tests/cs_router.evalset.json"]["agent"] == cs["id"]
    assert ev["eval/faq_bot.jsonl"]["agent"] == faq["id"]  # 이름이 경로에 있음
    assert ev["evals/shared.csv"]["agent"] is None  # 모름 → 고르면 넣음
    assert "package.json" not in ev
    assert ev["cs_router/tests/cs_router.evalset.json"]["multi_turn"] == 1


def test_rename_and_mlflow_record_and_record_in():
    from backend.modules import quality

    _, rows = C.parse_eval("cs.evalset.json", REPO["cs_router/tests/cs_router.evalset.json"])
    rows = C.rename_tool_calls(rows, [{"slot": "google_search", "action": "replace", "key": "system.ai.web_search"}])
    assert rows[1]["expected_tool_calls"][1] == {"name": "web_search", "arguments": {"q": "x"}, "was": "google_search"}
    rec = C.mlflow_record({**rows[1], "file": "cs.evalset.json"})
    assert rec["inputs"]["input"][-1] == {"role": "user", "content": "냉장고요"} and len(rec["inputs"]["input"]) == 3
    assert rec["expectations"]["expected_tool_calls"][1] == {"name": "web_search", "arguments": {"q": "x"}}
    ri = quality.RecordIn(**C.record_in({**rows[1], "file": "cs.evalset.json"}))  # 트랙 F 계약에 맞는 모양
    assert ri.tags["expected_tools"] == "refund_policy, web_search" and ri.history[1].role == "assistant"
    assert quality.record_of(ri)["inputs"]["input"]["messages"][-1]["content"] == "냉장고요"


def test_convert_one_with_plan_and_evals_adds_files():
    good = {"agent_py": "import mlflow\nfrom mlflow.pyfunc import ResponsesAgent\nclass A(ResponsesAgent):\n    pass\nAGENT = A()\n",
            "requirements": [], "changes": ["c"], "todo": [], "summary": "s", "instructions": "고객 문의에 답합니다",
            "test_questions": ["주문 어디?", " ", "환불?"]}
    seen = []

    async def chat(token, model, messages):
        seen.append(messages[1]["content"])
        return json.dumps(good, ensure_ascii=False)

    cs = agents()[0]
    evs = C.find_evals(REPO, agents())
    plan = [{"slot": "google_search", "action": "replace", "kind": "mcp", "key": "system.ai.web_search"},
            {"slot": "BuiltInCodeExecutor", "action": "later"}]
    steps = []
    r = asyncio.run(C.convert_one("t", cs, REPO, f"{SCH}.llm", "zz-test", SCH, chat=chat, plan=plan,
                                  evals=[e for e in evs if e["agent"] == cs["id"]], step=steps.append))
    assert steps == [2, 3, 4] and "Tool plan:" in seen[0]
    assert "databricks-mcp" in r["files"]["requirements.txt"]
    lines = [json.loads(x) for x in r["files"]["eval/dataset.jsonl"].splitlines()]
    assert len(lines) == 2 and lines[0]["inputs"]["input"][0]["content"].startswith("주문")
    assert r["instructions"] == "고객 문의에 답합니다" and r["test_questions"] == ["주문 어디?", "환불?"]
    assert "BuiltInCodeExecutor 도구 교체를 나중에 정하기" in r["todo"]
    for f in ("smoke_test.py", "eval/scorers.py"):
        compile(r["files"][f], f, "exec")
    assert "smoke_test.py" in r["files"]["MIGRATION.md"]


# ── 시험 실행 ─────────────────────────────────────────────────────────────────────────────────
def test_test_run_body_and_parse_smoke():
    b = C.test_run_body("/Users/me@x.com/agents/cs-router", "cs-router", ["q1", "q2"], "mlflow>=3.1\n# c\n\nopenai\n")
    t = b["tasks"][0]
    assert t["spark_python_task"]["python_file"] == "/Users/me@x.com/agents/cs-router/smoke_test.py"
    assert t["spark_python_task"]["source"] == "WORKSPACE"
    assert t["spark_python_task"]["parameters"][:2] == ["--experiment", "/Users/me@x.com/agents/cs-router-traces"]
    assert t["spark_python_task"]["parameters"][-4:] == ["--q", "q1", "--q", "q2"]
    assert b["environments"][0]["spec"]["dependencies"] == ["mlflow>=3.1", "openai"]
    assert "existing_cluster_id" not in t and "new_cluster" not in t  # 서버리스
    out = C.parse_smoke("x\nAGENT_STUDIO_RESULT " + json.dumps({"experiment_id": "1", "results": [{"q": 1}]}) + "\n")
    assert out["experiment_id"] == "1" and C.parse_smoke("nothing") is None
    it = {"eval_rows": [{"question": "a", "history": []}, {"question": "b", "history": [{"role": "user"}]}],
          "test_questions": ["z"]}
    assert C.test_questions_of(it) == ["a"] and C.test_questions_of({"test_questions": ["z"]}) == ["z"]
    assert C.test_questions_of({}) == ["무엇을 도와줄 수 있나요?"]


# ── 결과 받기 · 초안 이름 ─────────────────────────────────────────────────────────────────────
def test_pr_url_by_provider():
    assert C.pr_url("https://github.com/o/r.git", "gitHub", "main", "b") == "https://github.com/o/r/compare/main...b?expand=1"
    assert "merge_requests/new" in C.pr_url("https://gitlab.com/o/r", "gitLab", None, "b")
    assert "pullrequestcreate" in C.pr_url("https://dev.azure.com/o/p/_git/r", "azureDevOpsServices", "dev", "b")
    assert "pull-requests/new" in C.pr_url("https://bitbucket.org/o/r", "bitbucketCloud", "main", "b")
    assert C.pr_url(None, None, None, "b") is None and C.pr_url("https://git.example.com/r", "x", "m", "b") is None


def test_zip_of_and_agent_name():
    z = zipfile.ZipFile(io.BytesIO(C.zip_of([{"slug": "a", "files": {"agent.py": "x", "eval/dataset.jsonl": "{}"}},
                                             {"slug": "b", "files": {"agent.py": "y"}}])))
    assert sorted(z.namelist()) == ["a/agent.py", "a/eval/dataset.jsonl", "b/agent.py"]
    assert C.agent_name("cs_router", set()) == "cs-router"
    assert C.agent_name("cs_router", {"cs-router"}) == "cs-router-migrated"
    assert C.agent_name("cs_router", {"cs-router", "cs-router-migrated"}) == "cs-router-migrated-2"
    assert C.agent_name("1x", set()) == "agent-1x" and C.agent_name("ab", set()) == "ab-agent"
    from backend.modules.builder import NAME_RE
    assert all(NAME_RE.match(C.agent_name(n, set())) for n in ("cs_router", "A" * 80, "faq-bot", "x"))
    assert C.display_of("cs_router") == "cs router"


def test_merge_reqs_keeps_versioned_once():
    assert C.merge_reqs(["mlflow", "mlflow>=3.1", "databricks-sdk", "databricks_sdk", "# c", ""]) == ["databricks-sdk", "mlflow>=3.1"]


def test_find_git_folder_walks_up_and_accepts_directory_git_folders():
    class St:
        def __init__(self, t, i):
            self.object_type, self.object_id = t, i

    class R:
        def __init__(self, i):
            self.url, self.provider, self.branch, self.path = "https://github.com/o/r", "gitHub", "main", "/Users/me/repo"

    class W:
        class workspace:
            @staticmethod
            def get_status(p):
                return {"/Users/me/repo/agents": St("DIRECTORY", 2), "/Users/me/repo": St("DIRECTORY", 1),
                        "/Users/me": St("DIRECTORY", 0)}[p]

        class repos:
            @staticmethod
            def get(i):
                if i != 1:
                    raise RuntimeError("not a repo")
                return R(i)

    g = C.find_git_folder(W, "/Workspace/Users/me/repo/agents")
    assert g == {"id": 1, "path": "/Users/me/repo", "url": "https://github.com/o/r", "provider": "gitHub", "branch": "main"}
    assert C.find_git_folder(W, "/Users/me") is None


def test_convert_blanks_package_init_that_imports_old_entry():
    repo = {"cs_router/agent.py": REPO["cs_router/agent.py"], "cs_router/tools.py": REPO["cs_router/tools.py"],
            "cs_router/__init__.py": "from . import agent\n"}
    good = {"agent_py": "from mlflow.pyfunc import ResponsesAgent\nclass A(ResponsesAgent):\n    pass\nAGENT = A()\n",
            "requirements": ["mlflow"], "changes": [], "todo": []}

    async def chat(token, model, messages):
        return json.dumps(good)

    a = C.find_agents(repo)[0]
    r = asyncio.run(C.convert_one("t", a, repo, "m", "zz", SCH, chat=chat))
    assert "import" not in r["files"]["cs_router/__init__.py"] and r["files"]["cs_router/tools.py"] == repo["cs_router/tools.py"]
    assert any("__init__.py" in c for c in r["changes"])
    assert "mlflow==" in r["files"]["requirements.txt"] and "\nmlflow\n" not in "\n" + r["files"]["requirements.txt"]


class _W:
    def __init__(self, run, output=None):
        self.run, self.output, self.calls = run, output or {}, []
        outer = self

        class Api:
            def do(self, method, path, query=None, body=None):
                outer.calls.append((method, path))
                return outer.run if path.endswith("/runs/get") else outer.output if path.endswith("get-output") else {}
        self.api_client = Api()


def _fake(monkeypatch, w):
    class D:
        def user(self, token):
            return w
    monkeypatch.setattr(C, "_dbx", lambda: D())
    monkeypatch.setattr(C, "_host", lambda: "https://h")


def test_poll_running_passed_and_stuck_library_install(monkeypatch):
    w = _W({"state": {"life_cycle_state": "RUNNING"}, "tasks": [{"run_id": 2, "state": {"life_cycle_state": "RUNNING"}}]})
    _fake(monkeypatch, w)
    assert C._poll("t", {"run_id": 1})["state"] == "running"
    res = {"experiment_id": "9", "results": [{"question": "q", "answer": "a", "trace_id": "tr-1", "seconds": 1.0}]}
    w = _W({"state": {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}, "run_page_url": "u",
            "tasks": [{"run_id": 2, "state": {"life_cycle_state": "TERMINATED", "result_state": "SUCCESS"}}]},
           {"logs": "x\nAGENT_STUDIO_RESULT " + json.dumps(res)})
    _fake(monkeypatch, w)
    t = C._poll("t", {"run_id": 1})
    assert t["state"] == "passed" and t["results"][0]["trace_url"] == "https://h/ml/experiments/9/traces?selectedEvaluationId=tr-1"
    assert t["experiment_url"] == "https://h/ml/experiments/9/traces"
    w = _W({"state": {"life_cycle_state": "RUNNING"}, "tasks": [{"run_id": 2, "state": {
        "life_cycle_state": "INTERNAL_ERROR", "result_state": "FAILED", "state_message": "Library installation failed: pip could not resolve"}}]})
    _fake(monkeypatch, w)
    t = C._poll("t", {"run_id": 1})
    assert t["state"] == "failed" and t["message"].startswith("의존성 설치 실패") and ("POST", "/api/2.2/jobs/runs/cancel") in w.calls


def test_merge_reqs_pins_known_packages():
    r = C.merge_reqs(["mlflow>=3.1", "langgraph", "langchain-core>=1.0", "requests", "openai-agents==0.1"], C.KNOWN_PINS)
    assert r == ["langchain-core==1.9.1", "langgraph==1.2.25", f"{C.KNOWN_PINS['mlflow']}", "openai-agents==0.1", "requests"]
