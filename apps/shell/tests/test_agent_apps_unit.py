"""/api/release agent-apps helpers — stage from the native app ACL · view · routes registered (no workspace)."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "packages" / "agent-app-template" / "src"))

from backend.modules import release  # noqa: E402


def test_stage_follows_app_acl():
    b = [{"group_name": "agt-hr-regs-owners"}, {"group_name": "agt-hr-regs-developers"}]
    assert release.stage_of(b, "hr-regs") == "trial"
    assert release.stage_of(b + [{"group_name": "agt-hr-regs-users"}], "hr-regs") == "general"
    assert release.stage_of(b + [{"group_name": "agt-other-users"}], "hr-regs") == "general"  # shared wider


def test_view_combines_publish_result_and_app_state():
    r = {"agent_id": "a1", "display_name": "규정", "project_key": "hr-regs", "semver": "0.2.0", "name": "regs-helper",
         "compiled": {"runtime_kind": "agent_app", "app_name": "agent-bricks-regs-helper-2e63", "app_url": "https://u",
                      "memory_store": "regs-helper-2e63-memory", "trace_tables": ["c.agt_hr_regs.regs_helper_otel_spans"]},
         "spec": {"spec": {"memory": {"long_term": "per_user"}}}, "last_used_at": None, "created_at": None}
    v = release._view(r, {"app_state": "UNAVAILABLE", "compute_state": "STOPPED"})
    assert v["state"] == "stopped" and v["memory_on"] and v["app_name"].startswith("agent-bricks-")
    v = release._view(r, {"app_state": "RUNNING", "compute_state": "ACTIVE"},
                      [{"group_name": "agt-hr-regs-users", "levels": ["CAN_USE"]}])
    assert v["state"] == "ready" and v["stage"] == "general"


def test_agent_app_routes_registered():
    paths = {(r.path, tuple(sorted(r.methods))) for r in release.router.routes}
    for p, m in (("/api/release/agent-apps", "GET"), ("/api/release/agent-apps/policy", "PUT"),
                 ("/api/release/agent-apps/{agent_id}", "GET"), ("/api/release/agent-apps/{agent_id}/wake", "POST"),
                 ("/api/release/agent-apps/{agent_id}/stage", "PUT"), ("/api/release/agent-apps/sweep", "POST"),
                 ("/api/release/agent-apps/{agent_id}/memory", "DELETE")):
        assert any(pp == p and m in ms for pp, ms in paths), (p, m)
    assert "system.billing.usage" in release.COST_SQL
