"""T190K — 과제별 코딩 에이전트 · 코드 옮기기 규칙 (DB · Databricks 없이 순수 함수 · 가짜 원천)."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile

import pytest
import yaml

from backend.errors import Problem
from backend.modules import coding as C

SCH = "cat.agt_zz_test"
HOST = "https://ws.cloud.databricks.com"


def models():
    return C.model_fit([
        {"name": f"{SCH}.llm", "supported_api_types": ["mlflow/v1/chat/completions", "anthropic/v1/messages"],
         "destination": "system.ai.databricks-claude-sonnet-5-5"},
        {"name": f"{SCH}.gpt", "supported_api_types": ["openai/v1/responses", "codex/v1/responses"]},
    ])


# ── 설정 ──────────────────────────────────────────────────────────────────────────────────────
def test_normalize_settings_orders_and_validates():
    s = C.normalize_settings(["copilot", "claude", "x"], ["users", "owners"], f"{SCH}.llm", "mcp", SCH)
    assert s == {"agents": ["claude", "copilot"], "roles": ["owners", "users"], "default_model": f"{SCH}.llm",
                 "skills_via": "mcp", "enabled": True}
    with pytest.raises(Problem) as e:
        C.normalize_settings([], ["owners"], None, "download", SCH)
    assert e.value.code == "CODING_AGENTS_EMPTY"
    with pytest.raises(Problem) as e:
        C.normalize_settings(["claude"], ["nobody"], None, "download", SCH)
    assert e.value.code == "CODING_ROLES_EMPTY"
    with pytest.raises(Problem) as e:  # 기본 모델은 과제 스키마 안의 서비스만
        C.normalize_settings(["claude"], ["owners"], "system.ai.claude-sonnet-5-5", "download", SCH)
    assert e.value.code == "CODING_MODEL_OUTSIDE"
    with pytest.raises(Problem):
        C.normalize_settings(["claude"], ["owners"], None, "git", SCH)


def test_model_fit_and_warnings():
    m = models()
    by = {x["short"]: x["fits"] for x in m}
    assert by["llm"] == {"claude": True, "codex": False, "copilot": True}
    assert by["gpt"] == {"claude": False, "codex": True, "copilot": True}
    assert C.fit_warnings(m, ["claude", "codex"]) == []
    w = C.fit_warnings(m[:1], ["claude", "codex"])
    assert [x["agent"] for x in w] == ["codex"] and "GPT" in w[0]["text"]


# ── 명령 ──────────────────────────────────────────────────────────────────────────────────────
def test_commands_use_project_schema_and_pass_cli_check():
    s = {"agents": ["claude", "codex", "copilot"], "roles": ["owners"], "default_model": f"{SCH}.llm",
         "skills_via": "download"}
    cmds = C.commands(HOST, SCH, s, has_mcp=True, has_skills=True)
    ids = [c["id"] for c in cmds]
    assert ids == ["install", "configure", "mcp", "skills", "launch-claude", "launch-codex", "launch-copilot", "check"]
    by = {c["id"]: c["cmd"] for c in cmds}
    assert by["configure"] == f"ug configure --workspace {HOST} --agents claude,codex,copilot --model-location {SCH}"
    assert by["mcp"] == f"ug mcp add --workspace {HOST} --agents claude,codex,copilot --location {SCH}"
    assert by["skills"] == f"ug skills add --location {SCH}"
    assert by["launch-claude"] == f"ug claude --model-location {SCH} --model {SCH}.llm"
    assert by["launch-codex"] == f"ug codex --model-location {SCH}"  # codex 에는 --model 옵션이 없음 (ug 0.1)
    for c in cmds:
        assert C.validate_command(c["cmd"]) == [], c


def test_commands_skills_via_mcp_and_no_mcp_or_skills():
    s = {"agents": ["claude"], "roles": ["owners"], "default_model": None, "skills_via": "mcp"}
    cmds = C.commands(HOST, SCH, s, has_mcp=False, has_skills=True)
    by = {c["id"]: c["cmd"] for c in cmds}
    assert "mcp" not in by and by["skills"] == f"ug skills add --via mcp --agents claude --location {SCH}"
    assert by["launch-claude"] == f"ug claude --model-location {SCH}"
    assert all(C.validate_command(c["cmd"]) == [] for c in cmds)
    assert [c["id"] for c in C.commands(HOST, SCH, s, has_mcp=False, has_skills=False)] == \
        ["install", "configure", "launch-claude", "check"]


def test_validate_command_catches_wrong_flags():
    assert C.validate_command("ug codex --model x") == ["ug codex 에 없는 옵션: --model"]
    assert C.validate_command("ug configure --provider a.b.c --model-location a.b") == \
        ["--provider 와 --model-location 은 함께 쓸 수 없음"]
    assert C.validate_command("ug configure --agents") == ["--agents 값이 없음"]
    assert C.validate_command("ug deploy") == ["없는 하위 명령: deploy"]
    assert C.validate_command("claude mcp add x") == ["ug 명령이 아님: claude mcp add x"]
    assert "skills add 의 --names 는 --location 과 함께 쓸 수 없음" in C.validate_command("ug skills add --names a.b.c --location a.b")


def test_agent_config_matches_official_schema_fields():
    s = {"agents": ["claude", "copilot"], "default_model": f"{SCH}.llm"}
    c = C.agent_config(SCH, s, mcp_names=[f"{SCH}.deepwiki"], has_skills=True)
    assert c["default_agent"] == "CODING_AGENT_CLAUDE_CODE"
    assert [e["agent"] for e in c["enabled_agents"]] == ["CODING_AGENT_CLAUDE_CODE", "CODING_AGENT_GITHUB_COPILOT"]
    assert c["enabled_agents"][0]["config"] == {"models": {"unity_catalog_location": SCH},
                                                "default_models": {"default_model": f"{SCH}.llm"}}
    assert c["enabled_agents"][1]["config"]["vscode_integration"] == {"enabled": True}  # Copilot 은 필수
    assert c["mcp_servers"] == {"names": [f"{SCH}.deepwiki"]} and c["skills"] == {"unity_catalog_location": SCH}
    assert "mcp_servers" not in C.agent_config(SCH, s, mcp_names=[], has_skills=False)


# ── 권한 점검 ──────────────────────────────────────────────────────────────────────────────────
def test_has_priv_direct_inherited_all_and_account_users():
    a = [{"principal": "agt-x-users", "privileges": [{"privilege": "EXECUTE", "inherited_from_type": "SCHEMA"}]},
         {"principal": "account users", "privileges": [{"privilege": "READ_METADATA"}]}]
    assert C.has_priv(a, "agt-x-users", "EXECUTE")
    assert not C.has_priv(a, "agt-x-developers", "EXECUTE")
    assert C.has_priv([{"principal": "g", "privileges": [{"privilege": "ALL_PRIVILEGES"}]}], "g", "READ_VOLUME")
    assert C.has_priv([{"principal": "account users", "privileges": [{"privilege": "EXECUTE"}]}], "g", "EXECUTE")
    assert C.has_priv([{"principal": "g", "privileges": ["EXECUTE"]}], "g", "EXECUTE")  # permissions 모양


def test_check_access_states_and_summary(monkeypatch):
    calls = []

    def fake(token, typ, name, principal):
        calls.append((typ, name, principal))
        if typ == "skill":
            return "no_group" if principal.endswith("-users") else "unknown"  # 읽기 실패 이유 그대로
        if principal.endswith("-users") and typ == "mcp_service":
            return []
        return [{"principal": principal, "privileges": [{"privilege": p} for p in ("USE_CATALOG", "USE_SCHEMA", "EXECUTE")]}]

    C._PERM_CACHE.clear()
    monkeypatch.setattr(C, "_effective", fake)
    t = C.access_targets("cat", SCH, models()[:1], [f"{SCH}.deepwiki"], [f"{SCH}.leave"])
    assert [x["priv"] for x in t] == ["USE_CATALOG", "USE_SCHEMA", "EXECUTE", "EXECUTE", "READ_VOLUME"]
    assert [x["fixable"] for x in t] == [False, True, True, True, True]
    rows = asyncio.run(C.check_access("tok", t, {"owners": "agt-zz-test-owners", "users": "agt-zz-test-users"}))
    st = {r["kind"]: r["groups"] for r in rows}
    assert st["model"] == {"owners": "ok", "users": "ok"}
    assert st["mcp"] == {"owners": "ok", "users": "missing"}
    assert st["skill"] == {"owners": "unknown", "users": "no_group"}
    assert C.access_summary(rows, ["owners", "users"]) == {"ok": False, "missing": 1, "unknown": 2, "fixable": 1}
    n = len(calls)
    asyncio.run(C.check_access("tok", t, {"owners": "agt-zz-test-owners"}))
    assert len(calls) == n  # 60초 캐시


def test_grant_command_is_rest_patch():
    t = {"type": "model_service", "name": f"{SCH}.llm", "priv": "EXECUTE"}
    cmd = C.grant_command(t, "agt-zz-test-users")
    assert cmd.startswith(f"databricks api patch /api/2.1/unity-catalog/permissions/model_service/{SCH}.llm --json ")
    assert json.loads(cmd.split("--json ", 1)[1].strip("'")) == {"changes": [{"principal": "agt-zz-test-users", "add": ["EXECUTE"]}]}


# ── 사용량 · 관리 ────────────────────────────────────────────────────────────────────────────────
def test_usage_rows_maps_known_agents():
    r = C.usage_rows([{"coding_agent": "claude-code", "requester": "a@x", "requests": "5", "model_requests": "4",
                       "mcp_calls": "1", "tokens": "1200", "sessions": "2", "last": "2026-12-15T10:00:00Z"},
                      {"coding_agent": "copilot-cli", "requester": "b@x", "requests": 1},
                      {"coding_agent": "zed", "requester": "c@x", "requests": 1}])
    assert [(x["agent"], x["agent_label"]) for x in r] == [("claude", "Claude Code"), ("copilot", "GitHub Copilot"), ("zed", "zed")]
    assert r[0]["tokens"] == 1200 and r[0]["sessions"] == 2 and r[1]["tokens"] == 0
    assert ":prefix" in C.USAGE_SQL and "session_metadata.coding_agent" in C.USAGE_SQL


def test_config_summary_empty_and_published():
    assert C.config_summary({}) == {"published": False}
    raw = {"coding_agent_configs": [{"update_time": "2026-12-01", "default_agent": "CODING_AGENT_CODEX", "enabled_agents": [
        {"agent": "CODING_AGENT_CODEX", "config": {"models": {"sources": ["system.ai.gpt-5"]},
                                                  "smart_routing": {"enabled": True}}}],
        "skills": {"names": ["main.s.review"]}}]}
    s = C.config_summary(raw)
    assert s["published"] and s["default_agent"] == "codex" and s["agents"][0]["label"] == "Codex"
    assert s["agents"][0]["smart_routing"] is True and s["skills"] == {"names": ["main.s.review"]}


# ── 코드 옮기기 ─────────────────────────────────────────────────────────────────────────────────
REPO = {
    "cs_router/agent.py": "from google.adk.agents import LlmAgent\nfrom .tools import lookup\n\nroot_agent = LlmAgent(name='router', model='gemini-2.5-flash', tools=[lookup])\n",
    "cs_router/tools.py": "def lookup(order_id: str) -> str:\n    return 'ok'\n",
    "faq/graph.py": "from langgraph.graph import StateGraph\n\ndef answer(state):\n    return state\n\ngraph = StateGraph(dict)\n",
    "util/helpers.py": "import os\n",
    "README.md": "# repo\n",
    "node_modules/x/graph.py": "from langgraph.graph import StateGraph\ngraph = StateGraph(dict)\n",
}


def test_find_agents_detects_frameworks_and_names():
    a = C.find_agents(REPO)
    assert [(x["name"], x["framework"]) for x in a] == [("cs_router", "adk"), ("faq", "langgraph")]
    assert a[0]["related"] == ["cs_router/tools.py"] and a[0]["models"] == ["gemini-2.5-flash"]
    assert a[1]["functions"] == ["answer"] and a[0]["functions"] == ["lookup"]  # 같은 폴더 도구 파일 포함
    assert C.framework_of("from langchain_openai import ChatOpenAI") == "langchain"
    assert C.framework_of("from agents import Agent, Runner") == "openai-agents"
    assert C.framework_of("import requests") is None


def test_read_zip_filters_and_strips_top_folder():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for k, v in REPO.items():
            z.writestr(f"my-repo/{k}", v)
        z.writestr("my-repo/image.png", b"\x89PNG")
    files = C.read_zip(buf.getvalue())
    assert "cs_router/agent.py" in files and "image.png" not in files
    assert not any(k.startswith("node_modules/") for k in files)  # 건너뛰는 폴더
    assert [x["name"] for x in C.find_agents(files)] == ["cs_router", "faq"]


GOOD = {"agent_py": "import mlflow\nfrom mlflow.pyfunc import ResponsesAgent\nclass A(ResponsesAgent):\n    pass\nAGENT = A()\nmlflow.models.set_model(AGENT)\n",
        "requirements": ["databricks-langchain"], "changes": ["모델 호출을 과제 모델 서비스로"], "todo": ["주문 조회 도구 확인"],
        "summary": "옮김"}


def test_parse_llm_json_fenced_and_invalid():
    d = C.parse_llm_json("```json\n" + json.dumps(GOOD, ensure_ascii=False) + "\n```")
    assert d["changes"] == ["모델 호출을 과제 모델 서비스로"]
    with pytest.raises(ValueError):
        C.parse_llm_json("no json here")
    with pytest.raises(ValueError):
        C.parse_llm_json(json.dumps({**GOOD, "agent_py": "print(1)"}))
    with pytest.raises(ValueError):
        C.parse_llm_json(json.dumps({**GOOD, "agent_py": "class A(ResponsesAgent): pass"}))  # AGENT 없음


def test_build_messages_includes_entry_related_and_model():
    a = C.find_agents(REPO)[0]
    m = C.build_messages(a, REPO, f"{SCH}.llm")
    assert f'"{SCH}.llm"' in m[0]["content"] and "ResponsesAgent" in m[0]["content"]
    assert "### FILE cs_router/agent.py" in m[1]["content"] and "### FILE cs_router/tools.py" in m[1]["content"]
    assert len(C.build_messages(a, REPO, "m", budget=20)[1]["content"]) < 400


def test_convert_one_with_fake_model_and_repair_round():
    seen = []

    async def chat(token, model, messages):
        seen.append(len(messages))
        return "oops" if len(seen) == 1 else json.dumps(GOOD, ensure_ascii=False)

    a = C.find_agents(REPO)[0]
    r = asyncio.run(C.convert_one("tok", a, REPO, f"{SCH}.llm", "zz-test", SCH, chat=chat))
    assert seen == [2, 4]  # 첫 답이 JSON 이 아니면 한 번 더 묻는다
    assert r["slug"] == "cs-router"
    assert set(r["files"]) == {"agent.py", "requirements.txt", "MIGRATION.md", "app.yaml", "start_server.py", "smoke_test.py",
                               "databricks.yml", "cs_router/tools.py", "cs_router/__init__.py"}
    assert r["syntax_ok"] is True
    assert "databricks-langchain" in r["files"]["requirements.txt"] and "mlflow==" in r["files"]["requirements.txt"]
    assert "주문 조회 도구 확인" in r["files"]["MIGRATION.md"]
    b = yaml.safe_load(r["files"]["databricks.yml"])
    assert b["resources"]["apps"]["agent_app"]["name"] == "agt-zz-test-cs-router"
    assert len(b["resources"]["apps"]["agent_app"]["name"]) <= 30
    assert yaml.safe_load(r["files"]["app.yaml"])["command"] == ["python", "start_server.py"]
    compile(r["files"]["start_server.py"], "start_server.py", "exec")
    assert "from agent import AGENT" in r["files"]["start_server.py"]


def test_schema_full_of_both_shapes():
    assert C.schema_full_of({"uc_schema": "cat.agt_a"}, "cat", "agt_a") == "cat.agt_a"
    assert C.schema_full_of({"uc_schema": "agt_a"}, "cat", "agt_x") == "cat.agt_a"
    assert C.schema_full_of({}, "cat", "agt_b") == "cat.agt_b"


def test_default_model_only_for_agents_it_fits():
    s = {"agents": ["claude", "codex"], "default_model": f"{SCH}.llm", "skills_via": "download"}
    fits = {"claude": True, "codex": False, "copilot": True}
    c = C.agent_config(SCH, s, mcp_names=[], has_skills=False, fits=fits)
    assert "default_models" in c["enabled_agents"][0]["config"] and "default_models" not in c["enabled_agents"][1]["config"]
    by = {x["id"]: x["cmd"] for x in C.commands(HOST, SCH, s, has_mcp=False, has_skills=False, fits={"claude": False})}
    assert "--model " not in by["launch-claude"]
