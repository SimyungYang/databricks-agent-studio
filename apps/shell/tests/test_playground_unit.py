"""플레이그라운드 pure rules + the tool-calling loop with a fake gateway (no network, no DB)."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.modules import playground as pg


def test_model_label_and_profile():
    assert pg.model_label("system.ai.claude-sonnet-5-5") == "Claude Sonnet 5.5"
    assert pg.model_label("system.ai.gpt-5-5") == "GPT 5.5"
    assert pg.model_profile("system.ai.claude-haiku-5-5", 1.43, 7.14) == {"speed": "빠름", "cost": "낮음", "price_in": 1.43, "price_out": 7.14}
    assert pg.model_profile("system.ai.claude-opus-5-5", 57.1, 285.7)["cost"] == "높음"
    assert pg.model_profile("system.ai.claude-sonnet-5-5", 28.6, 142.9)["cost"] == "보통"
    assert pg.model_profile("system.ai.x")["cost"] == "알 수 없음"
    assert pg.estimate_cost(28.0, 140.0, {"prompt_tokens": 1_000_000, "completion_tokens": 0}) == 28.0
    assert pg.estimate_cost(None, None, {"prompt_tokens": 1}) is None


def test_parse_limits_and_provider():
    d = ("Claude Sonnet 5.5 is Anthropic's model ... It supports a 1 million token context window and up to "
         "128,000 output tokens.")
    assert pg.parse_limits(d) == {"context_tokens": 1_000_000, "max_output": 128000}
    assert pg.parse_limits("A 400K context model with 32K output tokens") == {"context_tokens": 400_000, "max_output": 32000}
    assert pg.parse_limits("") == {"context_tokens": None, "max_output": None}
    assert pg.parse_limits("It supports a context length of 1,048,576 tokens")["context_tokens"] == 1_048_576
    assert pg.parse_limits("supports a context length of 1M tokens")["context_tokens"] == 1_000_000
    assert pg.parse_limits("features a 400K total token context window")["context_tokens"] == 400_000
    assert pg.provider_of("claude", "system.ai.claude-haiku-5-5") == "Anthropic"
    assert pg.provider_of("gpt-oss", "system.ai.gpt-oss-20b").startswith("OpenAI")
    assert pg.provider_of(None, "system.ai.meta-llama-3-1-8b-instruct") == "Meta"
    assert pg.provider_of(None, "c.s.my_model") == "기타"


def test_supported_params_follow_model():
    ids = lambda p: [x["id"] for x in p]  # noqa: E731
    # Claude 5.x: no temperature / top_p (measured), effort + stop + JSON
    assert ids(pg.supported_params({}, "system.ai.claude-haiku-5-5")) == ["reasoning_effort", "max_tokens", "stop", "response_format"]
    # Claude 4.x: temperature 0~1 + thinking budget
    p = pg.supported_params({}, "system.ai.claude-sonnet-4-6", max_output=64000)
    assert ids(p) == ["temperature", "max_tokens", "stop", "thinking_budget", "response_format"]
    assert p[0]["max"] == 1.0 and p[1]["max"] == 32000
    # GPT-5/6: effort, no temperature, no stop
    assert ids(pg.supported_params({"openai_reasoning": True}, "system.ai.gpt-6-1-terra")) == ["reasoning_effort", "max_tokens", "response_format"]
    # open reasoning (gpt-oss) · plain open model
    assert ids(pg.supported_params({"openai_reasoning": True}, "system.ai.gpt-oss-20b"))[0] == "reasoning_effort"
    p = pg.supported_params({}, "system.ai.llama-4-maverick", max_output=4096)
    assert ids(p) == ["temperature", "top_p", "max_tokens", "stop"] and p[0]["max"] == 2.0 and p[2]["max"] == 4096
    pg._LEARNED["system.ai.llama-4-maverick"] = {"top_p"}
    try:
        assert "top_p" not in ids(pg.supported_params({}, "system.ai.llama-4-maverick"))
    finally:
        pg._LEARNED.pop("system.ai.llama-4-maverick")


def test_clamp_params_resets_out_of_range():
    specs = pg.supported_params({}, "system.ai.claude-sonnet-4-6", max_output=8192)
    out, reset = pg.clamp_params({"temperature": 1.7, "max_tokens": 4000, "reasoning_effort": "high", "stop": "x"}, specs)
    assert out == {"temperature": 0.5, "max_tokens": 4000.0, "stop": "x"} and reset == ["temperature"]


def test_chat_body_params():
    b = pg.chat_body("m", [], temperature=0.3, top_p=0.9, stop=["a", "", "b"], max_tokens=4000, thinking_budget=2048,
                     response_format="json", stream=False)
    assert b["thinking"] == {"type": "enabled", "budget_tokens": 2048} and "temperature" not in b and "top_p" not in b
    assert b["stop"] == ["a", "b"] and b["response_format"] == {"type": "json_object"}
    b = pg.chat_body("m", [], temperature=0.3, top_p=0.9, max_tokens=500, stream=False)
    assert b["temperature"] == 0.3 and b["top_p"] == 0.9 and "thinking" not in b
    b = pg.chat_body("m", [], max_tokens=1100, thinking_budget=1024, stream=False)
    assert b["max_tokens"] > b["thinking"]["budget_tokens"]


ENDPOINTS = [
    {"name": "databricks-claude-haiku-5-5", "task": "llm/v1/chat", "endpoint_type": "FOUNDATION_MODEL_API",
     "capabilities": {"function_calling": True},
     "config": {"served_entities": [{"foundation_model": {
         "name": "system.ai.databricks-claude-haiku-5-5", "display_name": "Claude Haiku 5.5", "model_class": "claude",
         "description": "A 200K token context window and up to 64,000 output tokens.", "price": "7.14", "input_price": "1.43"}}]}},
    {"name": "databricks-gte-large-en", "task": "llm/v1/embeddings", "config": {"served_entities": [{}]}},
]
SERVICES = [{"name": "system.ai.claude-haiku-5-5", "supported_api_types": ["mlflow/v1/chat/completions"],
             "capabilities": {"function_calling": True, "reasoning": False}},
            {"name": "system.ai.gpt-6-1-terra", "supported_api_types": ["mlflow/v1/chat/completions"], "capabilities": {}},
            {"name": "system.ai.gte-large-en", "supported_api_types": ["mlflow/v1/embeddings"]},
            {"name": "c.agt_x.llm", "capabilities": {}}]


def test_catalog_lists_everything_and_locks_by_tier():
    services = [s for s in SERVICES if pg.is_chat_service(s)]
    assert [s["name"] for s in services] == ["system.ai.claude-haiku-5-5", "system.ai.gpt-6-1-terra", "c.agt_x.llm"]
    meta = pg.endpoint_meta(ENDPOINTS)
    assert set(meta) == {"system.ai.claude-haiku-5-5"} and meta["system.ai.claude-haiku-5-5"]["max_output"] == 64000
    items = pg.catalog_items(services, meta, project_service="c.agt_x.llm", routed="system.ai.claude-haiku-5-5",
                             allowed=["system.ai.claude-haiku-5-5"], tier_label="표준", project_key="x")
    by = {i["name"]: i for i in items}
    assert items[0]["name"] == "c.agt_x.llm" and items[0]["kind"] == "project" and not items[0]["locked"]
    assert items[0]["label"] == "과제 기본 모델 · Claude Haiku 5.5" and items[0]["context_tokens"] == 200_000
    assert not by["system.ai.claude-haiku-5-5"]["locked"] and by["system.ai.claude-haiku-5-5"]["provider"] == "Anthropic"
    g = by["system.ai.gpt-6-1-terra"]
    assert g["locked"] and "표준" in g["lock_reason"] and g["request_url"] == "/projects/x/model" and g["reasoning"]
    assert [p["id"] for p in g["params"]][0] == "reasoning_effort"
    # no tier list → nothing locked
    assert not any(i["locked"] for i in pg.catalog_items(services, meta, project_service="c.agt_x.llm", routed=None,
                                                         allowed=[], tier_label="표준", project_key="x"))


def test_param_rejected():
    assert pg.param_rejected("BAD_REQUEST: Model us.anthropic.claude-haiku-5-5 does not support the temperature parameter.") == "temperature"
    assert pg.param_rejected("Unsupported value: 'temperature' does not support 0.2 with this model") == "temperature"
    assert pg.param_rejected("does not support sampling parameters: top_p") == "top_p"
    assert pg.param_rejected("Unsupported parameter: 'stop' is not supported with this model.") == "stop"
    assert pg.param_rejected('"thinking.type.enabled" is not supported for this model') == "thinking_budget"
    assert pg.param_rejected("reasoning_effort is not supported") == "reasoning_effort"
    assert pg.param_rejected("rate limited") is None
    assert pg._param_key("thinking_budget") == ("thinking",)


@pytest.mark.parametrize("path,kind", [
    ("/ai-gateway/mcp-services/system.ai.web_search", "managed"),
    ("/ai-gateway/mcp-services/c.agt_x.deepwiki", "mcp_service"),
    ("/api/2.0/mcp/functions/system/ai", "functions"),
    ("/api/2.0/mcp/vector-search/c/agt_x/kb_regs_idx", "search"),
    ("/api/2.0/mcp/genie/01f1f47bbb251cdbac5b0198572080cd", "genie"),
    ("/api/2.0/mcp/external/agt_zz_test_deepwiki", "connection"),
    ("/ai-gateway/skills/?schema=c.agent_platform", "skills"),
    ("https://mcp-example-1234567890123456.aws.databricksapps.com/mcp", "app"),
    ("https://evil.example.com/mcp", None),
    ("/api/2.0/secrets/list", None),
    ("/ai-gateway/mcp-services/../../x", None),
])
def test_tool_path_allowlist(path, kind):
    assert pg.tool_path_kind(path) == kind


def test_tool_url_refuses_unknown():
    assert pg.tool_url("https://h", "/api/2.0/mcp/genie/01f1f47bbb251cdbac5b0198572080cd").startswith("https://h/api")
    with pytest.raises(pg.Problem):
        pg.tool_url("https://h", "https://evil.example.com/mcp")


def test_skills_mcp_only_load_and_files():
    out = pg.classify("skills", [{"name": "load_skill"}, {"name": "skill_c.s.x"}, {"name": "create_skill"}])
    assert [t["selectable"] for t in out] == [True, False, False]
    assert pg.classify("managed", [{"name": "web_search"}])[0]["selectable"]


def test_model_tool_name_unique_and_short():
    taken: set[str] = set()
    a = pg.model_tool_name("web_search", taken)
    b = pg.model_tool_name("web_search", taken)
    long = pg.model_tool_name("x" * 90, taken)
    assert a == "web_search" and b == "web_search_2" and len(long) <= 64
    assert pg.model_tool_name("skill_c.s.x", set()) == "skill_c_s_x"


def test_stream_acc_merges_text_tool_calls_usage():
    acc = pg.StreamAcc()
    acc.add({"choices": [{"delta": {"content": "안녕"}}], "usage": {"prompt_tokens": 10, "completion_tokens": None}})
    acc.add({"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "web_search", "arguments": "{\"q"}}]}}]})
    acc.add({"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "uery\":\"x\"}"}}]}, "finish_reason": "tool_calls"}],
             "usage": {"prompt_tokens": 10, "completion_tokens": 7}})
    assert acc.text == "안녕" and acc.finish == "tool_calls"
    assert acc.tool_calls() == [{"id": "c1", "name": "web_search", "arguments": "{\"query\":\"x\"}"}]
    assert acc.usage == {"prompt_tokens": 10, "completion_tokens": 7}
    assert pg.merge_usage({"prompt_tokens": 1, "completion_tokens": 2}, acc.usage)["total_tokens"] == 20


def test_mcp_text():
    assert pg.mcp_text({"content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}]}) == ("a\nb", False)
    assert pg.mcp_text({"content": [], "structuredContent": {"x": 1}, "isError": True}) == ('{"x": 1}', True)


def test_chat_body_reasoning_drops_temperature():
    b = pg.chat_body("m", [], temperature=0.3, max_tokens=100, reasoning_effort="low", tools=[])
    assert "temperature" not in b and b["reasoning_effort"] == "low" and b["stream"] is True
    b = pg.chat_body("m", [], temperature=0.3, max_tokens=100, reasoning_effort=None, tools=[{"x": 1}], stream=False)
    assert b["temperature"] == 0.3 and b["tools"] == [{"x": 1}] and "stream" not in b


CFG = {"model": "system.ai.claude-haiku-5-5", "system": "짧게 답합니다", "question": "안녕", "temperature": 0.2,
       "max_tokens": 512, "reasoning_effort": None,
       "tools": [{"path": "/ai-gateway/mcp-services/system.ai.web_search", "label": "웹 검색", "tools": ["web_search"]}],
       "functions": [{"name": "get_weather", "description": "날씨", "parameters": {"type": "object", "properties": {}}}]}


def test_code_snippets_have_no_token_and_compile():
    s = pg.code_snippets(CFG, "https://host")
    assert set(s) == {"curl", "python", "sql", "notebook"}
    assert "<개인 토큰>" in s["curl"] and "/ai-gateway/mlflow/v1/chat/completions" in s["curl"]
    assert "tools/call" in s["curl"] and "https://host/ai-gateway/mcp-services/system.ai.web_search" in s["python"]
    compile(s["python"], "snippet.py", "exec")
    assert "ai_query(" in s["sql"] and "'system.ai.claude-haiku-5-5'" in s["sql"] and "'temperature', 0.2" in s["sql"]
    assert s["notebook"].startswith("# Databricks notebook source") and "%pip install" in s["notebook"]
    s2 = pg.code_snippets({**CFG, "tools": [], "functions": []}, "https://host")
    compile(s2["python"], "snippet.py", "exec")


def test_sql_model_name_uses_routed_system_model():
    assert pg.sql_model_name("c.agt_x.llm", "system.ai.databricks-claude-sonnet-5-5") == "system.ai.claude-sonnet-5-5"
    assert pg.sql_model_name("system.ai.gpt-5-5", None) == "system.ai.gpt-5-5"


def test_spec_tools_mapping():
    tools, skipped = pg.spec_tools([
        {"path": "/ai-gateway/mcp-services/system.ai.web_search", "label": "웹", "tools": ["web_search"]},
        {"path": "/api/2.0/mcp/functions/system/ai", "label": "함수", "tools": ["system__ai__python_exec"]},
        {"path": "/api/2.0/mcp/genie/01f1f47bbb251cdbac5b0198572080cd", "label": "숙박", "tools": ["query_space_x"]},
        {"path": "https://mcp-example-1234567890123456.aws.databricksapps.com/mcp", "label": "앱", "tools": ["a"]},
        {"path": "/api/2.0/mcp/vector-search/c/s/idx", "label": "색인", "tools": ["c__s__idx"]},
        {"path": "/ai-gateway/skills/?schema=c.agent_platform", "label": "스킬", "tools": ["load_skill"]},
    ])
    kinds = [(t["kind"], t["id"]) for t in tools]
    assert kinds == [("mcp_service", "web_search"), ("uc_function", "python_exec"), ("genie_agent", "genie_01f1f47b"),
                     ("app_mcp", "mcp_example")]
    assert tools[1]["function"] == "system.ai.python_exec" and tools[3]["app_name"] == "mcp-example"
    assert skipped == ["색인"]


def test_apply_playground_spec_validates():
    from agent_spec import ProjectContext, build_spec, load_templates, validate_spec

    from backend.app import ROOT

    t = load_templates(ROOT.parents[1] / "templates")["business-data-assistant"]
    pctx = ProjectContext(key="zz-test", catalog="c", platform_schema="agent_platform", schema_prefix="agt_",
                          data_class="internal")
    raw = build_spec(t, pctx, name="pg-agent", display_name="시험", prompt_text="", skills=[])
    spec, notes = pg.apply_playground(raw, {**CFG, "skills": ["c.agent_platform.web-search"]}, "c.agt_zz_test.llm")
    assert spec["spec"]["instructions"]["text"] == "짧게 답합니다"
    assert spec["spec"]["model"]["service"] == "system.ai.claude-haiku-5-5" and spec["spec"]["model"]["temperature"] == 0.2
    assert [x["id"] for x in spec["spec"]["tools"]] == ["web_search"]
    assert spec["spec"]["skills"] == [{"ref": "c.agent_platform.web-search", "loading": "progressive"}]
    assert any("함수 정의" in n for n in notes)
    assert validate_spec(spec).ok, validate_spec(spec).errors


def test_slug():
    assert pg.slug("Web Helper!") == "web-helper"
    assert pg.slug("사내 규정").startswith("playground-") and len(pg.slug("사내 규정")) == 17
    assert pg.slug("사내 규정", "x-fallback") == "x-fallback"


def test_examples_only_generic():
    items = pg.examples({"document-summary"}, "c.agent_platform")
    ids = [i["id"] for i in items]
    assert ids[:3] == ["web", "code", "data"] and "document-summary" in ids and "ko-en-translation" not in ids
    for i in items:
        for t in i["tools"]:
            assert pg.tool_path_kind(t["path"]) is not None


def test_parse_sql_quotes():
    s = pg.parse_sql("/Volumes/c/s/knowledge/_playground/u/a'b.pdf")
    assert "a'b" not in s and "ai_parse_document" in s and "read_files('/Volumes/c/s/knowledge/_playground/u/ab.pdf'" in s


# ── the loop with a fake gateway ─────────────────────────────────────────────────
class FakeGW:
    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.bodies = []
        self.calls = []

    async def chat_stream(self, token, body):
        self.bodies.append(json.loads(json.dumps(body)))
        for ch in self.rounds.pop(0):
            yield ch

    async def mcp_call(self, token, url, name, args):
        self.calls.append((url, name, args))
        return {"content": [{"type": "text", "text": "검색 결과: 맑음"}]}


def _x():
    return SimpleNamespace(caller=SimpleNamespace(user_token="tok", email="u@x.com"), email="u@x.com")


async def _collect(gen):
    return [e async for e in gen]


def test_run_turn_tool_loop(monkeypatch):
    rounds = [
        [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "web_search",
                                                                                     "arguments": "{\"query\":\"서울 날씨\"}"}}]},
                       "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 50, "completion_tokens": 10}}],
        [{"choices": [{"delta": {"content": "서울은 "}}]}, {"choices": [{"delta": {"content": "맑습니다"}}],
                                                          "usage": {"prompt_tokens": 80, "completion_tokens": 5}}],
    ]
    fake = FakeGW(rounds)
    monkeypatch.setattr(pg, "GW", fake)
    body = pg.ChatIn(project_key="p", model="system.ai.claude-haiku-5-5", system="s",
                     messages=[pg.Msg(role="user", content="날씨?")],
                     attachments=[pg.Attachment(name="a.txt", text="첨부 내용")])
    index = {"web_search": {"kind": "mcp", "url": "https://h/mcp", "raw": "web_search", "label": "웹", "source": "managed"}}
    tools = [pg.openai_tool("web_search", "웹", {"type": "object", "properties": {"query": {"type": "string"}}})]
    ev = asyncio.run(_collect(pg.run_turn(_x(), body, tools, index)))
    kinds = [e[0] for e in ev]
    assert kinds == ["tool_call", "tool_result", "delta", "delta", "done", "_rec"]
    assert fake.calls == [("https://h/mcp", "web_search", {"query": "서울 날씨"})]
    assert ev[1][1]["ok"] and "맑음" in ev[1][1]["text"]
    done = ev[4][1]
    assert done["usage"]["prompt_tokens"] == 130 and done["tool_calls"] == 1 and done["steps"] == 2
    second = fake.bodies[1]["messages"]
    assert second[0]["role"] == "system" and "첨부 내용" in second[0]["content"]
    assert second[-1] == {"role": "tool", "tool_call_id": "c1", "content": "검색 결과: 맑음"}
    rec = ev[5][1]
    assert [s["kind"] for s in rec["spans"]] == ["llm", "tool", "llm"] and rec["answer"] == "서울은 맑습니다"


def test_run_turn_function_definition_not_executed(monkeypatch):
    rounds = [
        [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "f1", "function": {"name": "get_weather", "arguments": "{}"}}]}}]}],
        [{"choices": [{"delta": {"content": "날씨 함수를 부르려 합니다"}}]}],
    ]
    fake = FakeGW(rounds)
    monkeypatch.setattr(pg, "GW", fake)
    body = pg.ChatIn(project_key="p", model="m", messages=[pg.Msg(role="user", content="날씨")])
    index = {"get_weather": {"kind": "function_def", "raw": "get_weather", "label": "함수 정의", "source": "function_def"}}
    ev = asyncio.run(_collect(pg.run_turn(_x(), body, [], index)))
    tr = next(d for k, d in ev if k == "tool_result")
    assert tr["pending"] and fake.calls == []


def test_run_turn_gateway_error(monkeypatch):
    class Boom(FakeGW):
        async def chat_stream(self, token, body):
            raise pg.GatewayError(429, "slow down")
            yield {}

    monkeypatch.setattr(pg, "GW", Boom([]))
    body = pg.ChatIn(project_key="p", model="m", messages=[pg.Msg(role="user", content="x")])
    ev = asyncio.run(_collect(pg.run_turn(_x(), body, [], {})))
    assert ev[0][0] == "error" and ev[0][1]["code"] == "RATE_LIMITED" and ev[-1][0] == "_rec"


def test_run_turn_retries_without_refused_temperature(monkeypatch):
    class Picky(FakeGW):
        async def chat_stream(self, token, body):
            self.bodies.append(dict(body))
            if "temperature" in body:
                raise pg.GatewayError(400, "Model x does not support the temperature parameter.")
            yield {"choices": [{"delta": {"content": "ok"}}]}

    fake = Picky([])
    monkeypatch.setattr(pg, "GW", fake)
    body = pg.ChatIn(project_key="p", model="system.ai.test-picky", temperature=0.3,
                     messages=[pg.Msg(role="user", content="x")])
    try:
        ev = asyncio.run(_collect(pg.run_turn(_x(), body, [], {})))
        assert [k for k, _ in ev][:2] == ["delta", "done"] and "temperature" not in fake.bodies[-1]
        assert pg._LEARNED["system.ai.test-picky"] == {"temperature"}
        ev = asyncio.run(_collect(pg.run_turn(_x(), body, [], {})))  # learned → no second refusal
        assert len(fake.bodies) == 3
    finally:
        pg._LEARNED.pop("system.ai.test-picky", None)


# ── 세션 작업 공간 ────────────────────────────────────────────────────────────────
def test_build_tools_adds_workspace_tools(monkeypatch):
    monkeypatch.setattr(pg, "_host", lambda: "https://h")
    tools, index = asyncio.run(pg.build_tools("tok", [], [], workspace=True))
    assert [t["function"]["name"] for t in tools] == ["workspace_run", "workspace_files", "workspace_read", "workspace_write"]
    assert index["workspace_run"]["kind"] == "workspace"


def test_run_turn_workspace_dispatch(monkeypatch):
    class WS:
        def __init__(self):
            self.calls = []

        async def call(self, name, args):
            self.calls.append((name, args))
            return "저장했습니다: out.csv", False

    rounds = [
        [{"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "w1", "function": {"name": "workspace_run",
                                                                                     "arguments": "{\"code\":\"print(1)\"}"}}]}}]}],
        [{"choices": [{"delta": {"content": "만들었습니다"}}]}],
    ]
    monkeypatch.setattr(pg, "GW", FakeGW(rounds))
    ws = WS()
    body = pg.ChatIn(project_key="p", model="m", workspace=True, messages=[pg.Msg(role="user", content="표 만들어")])
    index = {"workspace_run": {"kind": "workspace", "raw": "workspace_run", "label": "작업 공간", "source": "workspace"}}
    ev = asyncio.run(_collect(pg.run_turn(_x(), body, [], index, ws)))
    tr = next(d for k, d in ev if k == "tool_result")
    assert tr["ok"] and tr["workspace"] and ws.calls == [("workspace_run", {"code": "print(1)"})]


def test_apply_playground_workspace_is_sandbox_tool():
    from agent_spec import ProjectContext, build_spec, load_templates, validate_spec

    from backend.app import ROOT

    t = load_templates(ROOT.parents[1] / "templates")["business-data-assistant"]
    pctx = ProjectContext(key="zz-test", catalog="c", platform_schema="agent_platform", schema_prefix="agt_",
                          data_class="internal")
    raw = build_spec(t, pctx, name="pg-ws", display_name="시험", prompt_text="", skills=[])
    spec, _ = pg.apply_playground(raw, {**CFG, "tools": [], "functions": [], "workspace": True}, "c.agt_zz_test.llm")
    assert spec["spec"]["tools"][-1]["kind"] == "sandbox"
    assert validate_spec(spec).ok, validate_spec(spec).errors
    s = pg.code_snippets({**CFG, "workspace": True}, "https://host")
    assert "system.ai.sandbox" in s["python"]
    compile(s["python"], "x.py", "exec")


def test_project_model_services_are_unlocked_and_named():
    """T190I — 과제 × 모델 서비스 agt_<과제>.<모델 키> 는 정책 허용 목록 밖이어도 잠그지 않음 · 이름은 과제 모델 · <모델>."""
    svcs = [{"name": "c.agt_p.llm"}, {"name": "c.agt_p.claude_haiku_5_5"}, {"name": "system.ai.gpt-5-5"}, {"name": "c.other.x"}]
    items = {i["name"]: i for i in pg.catalog_items(svcs, {}, project_service="c.agt_p.llm", routed="system.ai.claude-sonnet-5-5",
                                                     allowed=["system.ai.claude-sonnet-5-5"], tier_label="일반", project_key="p")}
    assert items["c.agt_p.claude_haiku_5_5"]["locked"] is False
    assert items["c.agt_p.claude_haiku_5_5"]["label"] == "과제 모델 · Claude Haiku 5.5"
    assert items["c.agt_p.claude_haiku_5_5"]["kind"] == "custom"
    assert items["system.ai.gpt-5-5"]["locked"] is True and items["c.other.x"]["locked"] is True
    assert pg.model_label("c.s.gpt_5_5") == "GPT 5.5"
