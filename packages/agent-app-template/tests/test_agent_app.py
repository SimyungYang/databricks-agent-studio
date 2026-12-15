"""Per-agent app: naming · project build · deploy loop · policy · pools · pinned plan (no workspace calls)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from agent_app_template import apps, pools
from agent_app_template.build import PLAN_REL, AppConfig, agent_toml, app_yaml, build_project
from agent_app_template.deploy import STILL_DEPLOYING, DeployError, deploy, deploy_args
from agent_app_template.naming import app_name, deployment_name, store_names

ROOT = Path(__file__).resolve().parents[3]
AID = "01a26035-735b-7c51-8715-b424d8465434"


# ── naming ──────────────────────────────────────────────────────────────────────
def test_deployment_name_fits_the_30_char_app_limit_and_is_stable():
    for n in ("regs-helper", "a-very-long-agent-name-for-hr", "x", "z9", "leave-helper"):
        d = deployment_name(n, AID)
        assert len(d) <= 17 and d[0].isalpha() and not d.endswith("-")
        assert len(app_name(d)) <= 30 and app_name(d).startswith("agent-bricks-")
        assert d == deployment_name(n, AID)  # same agent → same app
    assert deployment_name("regs-helper", AID) != deployment_name("regs-helper", "other-id")
    assert deployment_name("regs-helper", AID).startswith("regs-helper-")


def test_deployment_override_and_bad_values():
    assert deployment_name("x", AID, "my-agent") == "my-agent"
    for bad in ("My-Agent", "1abc", "a" * 18, "abc-"):
        with pytest.raises(ValueError):
            deployment_name("x", AID, bad)
    assert store_names("regs-helper-1c3e") == {"sessions": "regs-helper-1c3e-sessions", "memory": "regs-helper-1c3e-memory"}


# ── build ───────────────────────────────────────────────────────────────────────
def _cfg(memory=False):
    d = deployment_name("regs-helper", AID)
    return AppConfig(deployment=d, experiment_name="/Shared/agent-studio/hr-regs/regs-helper", experiment_id="235",
                     catalog="c", platform_schema="agent_platform", agent_id=AID, memory=memory)


def _plan(cfg):
    return {"runtime_id": cfg.app, "agent_id": AID, "agent_name": "regs-helper", "display_name": "규정",
            "project_key": "hr-regs", "agent_version_id": "v1", "semver": "0.2.0", "spec_hash": "h",
            "allowed_groups": ["agt-hr-regs-users"], "experiment_id": "235", "model": {"service": "c.s.llm"},
            "prompt": {"text_snapshot": "규정에 답합니다"}, "harness": {"mode": "agent"},
            "memory": {"long_term": "per_user", "team_key": "hr-regs"}}


def test_agent_toml_declares_stores_tracing_and_user_auth():
    t = tomllib.loads(agent_toml(_cfg(memory=True)))
    assert t["agent"]["deployment_name"] == _cfg().deployment
    assert t["session_store"]["name"].endswith("-sessions") and t["memory_store"]["name"].endswith("-memory")
    assert t["tracing"]["experiment_name"] == "/Shared/agent-studio/hr-regs/regs-helper"
    assert t["auth"]["user"]["required"] is True and "ai-gateway" in t["auth"]["user"]["additional_api_scopes"]
    assert "memory_store" not in tomllib.loads(agent_toml(_cfg(memory=False)))  # off → unbound


def test_app_yaml_pins_plan_and_uc_trace_experiment():
    y = yaml.safe_load(app_yaml(_cfg()))
    env = {e["name"]: e["value"] for e in y["env"]}
    assert y["command"] == ["uv", "run", "start-server"]
    assert env["AS_PINNED_PLAN"] == PLAN_REL and env["AS_PINNED_AGENT_ID"] == AID
    assert env["AS_TRACE_EXPERIMENT_ID"] == "235" and env["AS_RUNTIME_ID"] == _cfg().app
    assert env["MLFLOW_EXPERIMENT_ID"] == "235"  # agentkit configure_tracing needs it (no-op spans otherwise)


def test_build_project_uses_the_runtime_source_and_vendors_harness(tmp_path):
    cfg = _cfg(memory=True)
    man = build_project(tmp_path / "p", repo_root=ROOT, plan=_plan(cfg), config=cfg)
    p = tmp_path / "p"
    for f in ("agent/studio.py", "runtime/main.py", "runtime/adapter.py", "pyproject.toml", ".agentbricks/project.toml",
              "vendor/harness/placements.py", "vendor/agent_spec/v1.py", PLAN_REL, "agent.toml", "app.yaml"):
        assert (p / f).exists(), f
    assert not list(p.rglob("__pycache__")) and not (p / "tests_studio").exists() and not (p / ".env").exists()
    assert json.loads((p / PLAN_REL).read_text())["agent_id"] == AID
    assert man["memory_store"] == f"{cfg.deployment}-memory"
    for f in p.rglob("*.py"):
        compile(f.read_text(encoding="utf-8"), str(f), "exec")


def test_build_rejects_a_plan_for_another_app(tmp_path):
    cfg = _cfg()
    with pytest.raises(ValueError):
        build_project(tmp_path / "p", repo_root=ROOT, plan={**_plan(cfg), "runtime_id": "rt-std-a"}, config=cfg)
    with pytest.raises(ValueError):
        build_project(tmp_path / "p", repo_root=ROOT, plan={**_plan(cfg), "agent_id": "x"}, config=cfg)


# ── pinned plan in the app ──────────────────────────────────────────────────────
def test_file_placement_store_serves_only_its_agent_and_fills_memory_store(tmp_path):
    from harness.placements import FilePlacementStore, PlacementNotFound

    cfg = _cfg()
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(_plan(cfg)), encoding="utf-8")
    st = FilePlacementStore(str(path), AID, memory_store_env="regs-helper-1c3e-memory")
    plan = asyncio.run(st.get(AID))
    assert plan.memory["store"] == "memory-stores/regs-helper-1c3e-memory" and plan.runtime_id == cfg.app
    with pytest.raises(PlacementNotFound):
        asyncio.run(st.get("someone-else"))
    with pytest.raises(ValueError):
        FilePlacementStore(str(path), "other-agent")
    off = {**_plan(cfg), "memory": {}}
    path.write_text(json.dumps(off), encoding="utf-8")
    assert asyncio.run(FilePlacementStore(str(path), memory_store_env="x-memory").get(AID)).memory == {}


def test_memory_store_id_passes_harness_rule():
    from harness.memory_tools import MemoryConfig

    c = MemoryConfig.from_plan({"long_term": "per_user", "store": "memory-stores/regs-helper-1c3e-memory"}, "hr-regs")
    assert c.enabled


# ── deploy loop ─────────────────────────────────────────────────────────────────
def test_deploy_waits_through_exit_75_then_reads_the_record(tmp_path):
    rec = tmp_path / ".agentbricks"
    rec.mkdir()
    (rec / "deploy-agent-bricks-x-1.json").write_text(json.dumps({"result": {"url": "https://u", "memory_store": "x-1-memory",
                                                                               "uc_trace_tables": ["c.s.t_otel_spans"]}}))
    calls, codes = [], iter([0, STILL_DEPLOYING, STILL_DEPLOYING, 0])

    def runner(step, cmd, env, cwd=None, check=True):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, next(codes), "", "")

    out = deploy(str(tmp_path), "x-1", {}, runner=runner, sleep=lambda s: None)
    assert out["app_name"] == "agent-bricks-x-1" and out["url"] == "https://u" and out["memory_store"] == "x-1-memory"
    assert calls[0][-6:] == deploy_args("x-1", str(tmp_path))[-6:] and len(calls) == 4


def test_deploy_fails_on_other_exit_codes(tmp_path):
    codes = iter([0, 1])

    def runner(step, cmd, env, cwd=None, check=True):
        return subprocess.CompletedProcess(cmd, next(codes), "", "boom")

    with pytest.raises(DeployError):
        deploy(str(tmp_path), "x-1", {}, runner=runner, sleep=lambda s: None)


# ── permissions · cost policy ───────────────────────────────────────────────────
def test_app_acl_project_groups_use_shell_manages():
    acl = apps.app_acl("hr-regs", shell_sp="sp-1")
    assert {a["group_name"] for a in acl if "group_name" in a} == {"agt-hr-regs-owners", "agt-hr-regs-developers",
                                                                  "agt-hr-regs-users"}
    assert {"service_principal_name": "sp-1", "permission_level": "CAN_MANAGE"} in acl
    assert all(a["permission_level"] == "CAN_USE" for a in acl if "group_name" in a)


def test_cost_policy_scale_and_scale_to_zero_flag():
    p = apps.CostPolicy.from_dict({"min_instances": 0, "max_instances": 9})
    assert p.scale() == (1, 5)  # standard apps: 1..5 today
    z = apps.CostPolicy.from_dict({"scale_to_zero": True, "always_on": ["keep"], "max_instances": 2})
    assert z.scale("a") == (0, 2) and z.scale("keep") == (1, 2)
    assert not z.stops_idle() and p.stops_idle()
    assert apps.CostPolicy.from_dict({"idle_minutes": 1}).idle_minutes == 15


def test_idle_candidates():
    now = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
    rows = [{"agent_id": "a", "compute_state": "ACTIVE"}, {"agent_id": "b", "compute_state": "ACTIVE"},
            {"agent_id": "c", "compute_state": "STOPPED"}, {"agent_id": "d", "compute_state": "ACTIVE"},
            {"agent_id": "e", "compute_state": "ACTIVE", "deployed_at": now - timedelta(minutes=5)}]
    last = {"a": now - timedelta(hours=3), "b": now - timedelta(minutes=10), "d": now - timedelta(hours=5)}
    pol = apps.CostPolicy(idle_minutes=120, always_on=["d"])
    assert [r["agent_id"] for r in apps.idle_candidates(rows, last, pol, now)] == ["a"]
    assert apps.idle_candidates(rows, last, apps.CostPolicy(idle_stop=False), now) == []


def test_wake_state():
    assert apps.wake_state("RUNNING", "ACTIVE") == {"state": "ready"}
    assert apps.wake_state("UNAVAILABLE", "STOPPED")["state"] == "stopped"
    assert apps.wake_state("UNAVAILABLE", "STARTING")["state"] == "waking"
    assert apps.wake_state("DEPLOYING", "ACTIVE")["state"] == "waking"
    assert apps.wake_state("CRASHED", "ACTIVE")["state"] == "error"


# ── credential pools ────────────────────────────────────────────────────────────
def test_pool_ids_and_grants():
    spec = {"spec": {"tools": [{"id": "lookup", "kind": "http", "credential": {"pool_id": "p-1"}},
                               {"id": "x", "pool_id": "p-2"}, {"id": "y"}]}}
    assert pools.pool_ids(spec) == ["p-1", "p-2"] and pools.pool_ids({"spec": {"tools": []}}) == []
    sql = pools.grant_sql("00000000-0000-0000-0000-000000000000")
    assert any("UPDATE (paused, paused_reason, paused_at) ON connectors.pool_accounts" in s for s in sql)
    assert any("INSERT, UPDATE (status) ON connectors.pool_usage" in s for s in sql)
    assert not any("DELETE" in s or "ALL PRIVILEGES" in s for s in sql)
    with pytest.raises(ValueError):
        pools.grant_sql('x"; DROP TABLE y; --')
    r = pools.app_database_resource("projects/p/branches/b", "projects/p/branches/b/databases/d")
    assert r["postgres"]["permission"] == "CAN_CONNECT_AND_CREATE"


def test_app_acl_authorization_only_in_pinned_apps(monkeypatch):
    from harness.plan import PlacementPlan
    from harness.runner import AgentAccessDenied, UserInfo, authorize

    plan = PlacementPlan.model_validate(_plan(_cfg()))
    other = UserInfo("u@x", frozenset({"agt-other-users"}))
    monkeypatch.setenv("AS_AUTHZ", "app_acl")
    monkeypatch.delenv("AS_PINNED_PLAN", raising=False)
    with pytest.raises(AgentAccessDenied):  # shared runtime: plan groups still decide
        authorize(plan, other)
    monkeypatch.setenv("AS_PINNED_PLAN", PLAN_REL)
    authorize(plan, other)  # own app: Apps CAN_USE already checked the caller
    env = {e["name"]: e["value"] for e in yaml.safe_load(app_yaml(_cfg()))["env"]}  # by name, not position
    assert env["AS_AUTHZ"] == "app_acl" and env["AS_PINNED_PLAN"] == PLAN_REL


def test_build_renders_project_toml_when_bundle_sync_left_it_out(tmp_path):
    """Deployed publish Job (bundle sync skips the git-ignored .agentbricks/) — T190D2 실측 결함."""
    import shutil

    from agent_app_template.build import PROJECT_TOML

    repo = tmp_path / "repo"
    shutil.copytree(ROOT / "apps" / "harness-runtime", repo / "apps" / "harness-runtime",
                    ignore=shutil.ignore_patterns(".agentbricks", ".venv", "__pycache__", "vendor"))
    shutil.copytree(ROOT / "packages", repo / "packages", ignore=shutil.ignore_patterns("__pycache__", "node_modules", ".venv"))
    cfg = _cfg()
    man = build_project(tmp_path / "p", repo_root=repo, plan=_plan(cfg), config=cfg)
    assert (tmp_path / "p" / ".agentbricks" / "project.toml").read_text() == PROJECT_TOML
    assert ".agentbricks/project.toml" in man["copied"]
    assert not list((tmp_path / "p" / ".agentbricks").glob("deploy-*.json"))
