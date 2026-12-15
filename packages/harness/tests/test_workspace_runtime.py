"""Spec tool kind sandbox → session workspace tools on the shared runtime (T13)."""
import asyncio
from types import SimpleNamespace

from harness import workspace_runtime as wr


def _plan(tools):
    return SimpleNamespace(project_key="zz-test", tools=tools)


class _UC:
    config = SimpleNamespace(host="https://h", authenticate=lambda: {"Authorization": "Bearer t"})


SANDBOX = {"kind": "sandbox", "id": "workspace", "auth": "user", "risk": "write", "approval": "ask"}


def test_folder_matches_shell_drawer(monkeypatch):
    monkeypatch.setenv("AS_CATALOG", "cat")
    monkeypatch.delenv("AS_PROJECT_SCHEMA_PREFIX", raising=False)
    # same rule as backend.modules.playground.workspace_session (settings.project_schema + session_dir)
    assert wr.folder("zz-test", "kim.a@x.com", "pv-1234") == "/Volumes/cat/agt_zz_test/knowledge/_sessions/kim.a/pv-1234"


def test_no_sandbox_tool_or_no_session_means_no_workspace():
    assert wr.session_for(_plan([{"kind": "uc_function", "id": "f"}]), _UC(), "a@x.com", "s-1") is None
    assert wr.session_for(_plan([SANDBOX]), _UC(), "", "s-1") is None
    assert wr.session_for(_plan([SANDBOX]), _UC(), "a@x.com", "") is None
    assert asyncio.run(wr.langchain_tools(_plan([]), _UC(), "a@x.com", "s-1")) == []


def test_sandbox_tool_gives_four_tools_bound_to_the_session(monkeypatch):
    monkeypatch.setenv("AS_CATALOG", "cat")
    ws = wr.session_for(_plan([SANDBOX]), _UC(), "a@x.com", "pv-abcd")
    assert ws.root.endswith("/agt_zz_test/knowledge/_sessions/a/pv-abcd") and ws.session_id == "pv-abcd"
    tools = asyncio.run(wr.langchain_tools(_plan([SANDBOX]), _UC(), "a@x.com", "pv-abcd"))
    assert [t.name for t in tools] == ["workspace_run", "workspace_files", "workspace_read", "workspace_write"]


def test_gated_names_are_the_changing_tools_only():
    assert wr.gated_names(SANDBOX) == ["workspace_run", "workspace_write"]
    assert wr.gated_names({"kind": "uc_function", "id": "f"}) == []
