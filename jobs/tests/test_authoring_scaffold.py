"""authoring_scaffold Job — platform wiring on the real Agent Bricks CLI templates (CLI 0.12 in .venv311) +
argument building · output filtering (no workspace calls)."""

from __future__ import annotations

import json
import os
import py_compile
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "jobs" / "authoring_scaffold"))

import inject  # noqa: E402
import main as job  # noqa: E402

AB = shutil.which("agentbricks") or str(Path(sys.executable).parent / "agentbricks")

PLAN = {"project_key": "zz-test", "agent_id": "a-1", "name": "t-scf", "framework": "langgraph", "server": "agentbricks",
        "chat_app": False, "tools": [{"kind": "sandbox"}, {"kind": "genie-agent", "space_id": "0" * 32, "name": "sales"}],
        "platform": {"model": "c.agt_zz_test.llm", "instructions": "규정에 답합니다",
                     "skills": [{"ref": "c.agent_platform.cite-and-clarify", "description": "근거 인용"},
                                {"ref": "c.agt_zz_test.leave-rules"}],
                     "knowledge": [{"name": "regs", "index": "c.agt_zz_test.regs_index", "acl_column": "allowed_groups"}],
                     "require_approval": ["send_slack"],
                     "limits": {"profile": "readonly@1", "max_steps": 25, "model_call_limit": 14, "tool_call_limit": 5,
                                "poll_call_limit": 10},
                     "experiment": "/Shared/agent-studio/zz-test/t-scf-code", "memory": False},
        "destination": {"kind": "zip", "volume_dir": "/Volumes/c/agent_platform/artifacts/scaffolds/x"}}


def _init(tmp_path: Path, framework: str) -> Path:
    if not os.path.exists(AB):
        pytest.skip("agentbricks CLI not installed")
    d = tmp_path / framework
    env = dict(os.environ, AGENTBRICKS_DISABLE_AGENT_HINT="1")
    r = subprocess.run([AB, "-o", "json", *job.init_args(dict(PLAN, framework=framework), str(d))], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return d


@pytest.mark.parametrize("framework", ["langgraph", "openai"])
def test_wire_real_template_compiles_and_is_idempotent(tmp_path, framework):
    d = _init(tmp_path, framework)
    plan = dict(PLAN, framework=framework)
    out = inject.wire(str(d), plan)
    assert len(out["edits"]) == 7 and out["scopes"] == ["ai-gateway", "vectorsearch.vector-search-indexes"]
    for f in (d / "agent").glob("*.py"):
        py_compile.compile(str(f), doraise=True)
    src = (d / "agent" / "agent.py").read_text()
    assert "studio_spec.INSTRUCTIONS" in src and "studio_spec.MODEL" in src
    assert ("studio_platform.limit_middleware" in src) if framework == "langgraph" else ("max_turns=studio_spec.MAX_TURNS" in src)
    spec = (d / "agent" / "studio_spec.py").read_text()
    ns: dict = {}
    exec(compile(spec, "studio_spec", "exec"), ns)  # values only, no imports
    assert ns["SKILL_SCHEMAS"] == ["c.agent_platform", "c.agt_zz_test"] and ns["SKILLS_ALLOWED"] == ["load_skill", "get_skill_files"]
    assert "load_skill(full_name)" in ns["INSTRUCTIONS"] and "search_documents" in ns["INSTRUCTIONS"]
    assert ns["RECURSION_LIMIT"] == max(25 * 2 + 1, 14 * 8 + 10) and ns["MAX_TURNS"] == 14
    toml = (d / "agent.toml").read_text()
    assert toml.count("[auth.user]") == 1 and '"vectorsearch.vector-search-indexes"' in toml
    m = json.loads((d / ".agentstudio.json").read_text())
    assert m["project_key"] == "zz-test" and m["platform"]["knowledge"] == ["regs"] and len(m["wiring"]) == 7
    assert "## Agent Studio 연결" in (d / "AGENTS.md").read_text()
    # second run on the same folder changes nothing (serverless retry · re-wire)
    before = {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}
    assert inject.wire(str(d), plan)["edits"] == []
    assert (d / "agent.toml").read_text() == toml and (d / "agent" / "agent.py").read_bytes() == before[d / "agent" / "agent.py"]


def test_patch_fails_loudly_when_template_changes():
    with pytest.raises(inject.AnchorError) as e:
        inject.patch_agent("openai", "MODEL = 'x'\n")
    assert "model(0)" in str(e.value) and "instructions(0)" in str(e.value)


def test_merge_auth_scopes_keeps_existing():
    t = 'schema_version = 1\n\n[auth.user]\nadditional_api_scopes = ["sql"]\n\n[tracing]\nexperiment_name = "x"\n'
    out = inject.merge_auth_scopes(t, ["ai-gateway"])
    assert 'additional_api_scopes = ["ai-gateway", "sql"]' in out and "required = true" in out
    assert out.index("[tracing]") > out.index("[auth.user]") and inject.merge_auth_scopes(out, ["ai-gateway"]) == out
    assert inject.merge_auth_scopes(t, []) == t


def test_no_skills_no_knowledge_means_no_scopes_and_short_instructions():
    plan = json.loads(json.dumps(PLAN))
    plan["platform"].update(skills=[], knowledge=[], instructions="")
    assert inject.needed_scopes(plan) == []
    assert "스킬" not in inject.compose_instructions(plan["platform"])


def test_cli_args():
    a = job.init_args(PLAN, "/tmp/x")
    assert a[:7] == ["init", "--framework", "langgraph", "--server", "agentbricks", "--name", "t-scf"]
    assert "--disable-chat-app" in a and a[a.index("--session-store") + 1] == "t-scf-sessions" and a[-1] == "/tmp/x"
    assert "--session-store" not in job.init_args(dict(PLAN, server="custom"), "/tmp/x")
    assert job.tool_args({"kind": "mcp", "service": "system.ai.web_search"}, "/s") == \
        ["tools", "add", "mcp", "system.ai.web_search", "--source", "/s"]
    assert job.tool_args({"kind": "genie-agent", "space_id": "abc", "name": "sales", "auth": "user"}, "/s") == \
        ["tools", "add", "genie-agent", "abc", "--name", "sales", "--auth", "user", "--source", "/s"]
    assert job.tool_args({"kind": "uc-function", "function": "c.s.f"}, "/s")[3] == "c.s.f"


def test_files_of_skips_local_state(tmp_path):
    for rel in ("agent/agent.py", ".env", ".venv/bin/python", "agent/__pycache__/x.pyc", ".agentbricks/project.toml",
                ".agentbricks/mlflow.db", "agent.toml"):
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
    files = job.files_of(str(tmp_path))
    assert sorted(files) == [".agentbricks/project.toml", "agent.toml", "agent/agent.py"]
    z = zipfile.ZipFile(__import__("io").BytesIO(job.make_zip("t-scf", files)))
    assert sorted(z.namelist()) == ["t-scf/.agentbricks/project.toml", "t-scf/agent.toml", "t-scf/agent/agent.py"]
