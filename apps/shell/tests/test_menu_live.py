"""/api/menu storage against the REAL workspace (Files · Workspace API) — skipped without a Databricks profile.

Personal file goes to a test name in the caller's own home; the platform volume is only listed (read-only)."""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("DATABRICKS_CONFIG_PROFILE") or os.environ.get("AS_TEST_LIVE") == "0",
                                reason="needs a Databricks profile")


class LiveStore:
    def __new__(cls):
        from databricks.sdk import WorkspaceClient

        from backend.modules import menu as m

        class S(m.Store):
            def _client(self, token):  # local profile instead of an app user token
                return WorkspaceClient()

        return S()


def test_workspace_home_file_round_trip(monkeypatch):
    from databricks.sdk import WorkspaceClient

    from backend import state as st
    from backend.modules import menu as m
    from platform_core.config import Settings

    me = WorkspaceClient().current_user.me().user_name
    monkeypatch.setattr(m, "USER_FILE", ".agent-studio/menu.livetest.json")
    s = LiveStore()
    tag = uuid.uuid4().hex[:8]
    s.write_user("tok", me, {"config": {"hidden": ["playground"], "tag": tag}, "updated_at": "now"})
    got = s.read_user("tok", me)
    assert got["config"]["tag"] == tag and got["config"]["hidden"] == ["playground"]
    monkeypatch.setattr(m, "USER_FILE", f".agent-studio/missing-{tag}.json")
    assert s.read_user("tok", me) is None

    old = st._state
    st.set_state(SimpleNamespace(settings=Settings()))
    try:
        vs = s.list_versions(None, m.platform_dir())  # missing dir → [] · existing → sorted ints
        assert isinstance(vs, list) and all(isinstance(v, int) for v in vs)
        assert s.list_versions(None, m.platform_dir() + f"-none-{tag}") == []
    finally:
        st.set_state(old)
