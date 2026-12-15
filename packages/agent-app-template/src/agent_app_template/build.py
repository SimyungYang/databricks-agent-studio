"""Build the Agent Bricks project for one agent's own app (docs/impl-agent-apps.md 2장).

Project = the shared harness runtime source (``apps/harness-runtime``: DurableAgentServer + studio routes) + the
harness packages vendored + **one placement plan pinned** (``studio/plan.json``) + agent.toml · app.yaml rendered
for this agent. Pure file work (no workspace calls) so unit tests and the publish Job use the same code.
"""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from agent_app_template.naming import app_name, store_names

PLAN_REL = "studio/plan.json"
RUNTIME_ITEMS = ("agent", "runtime", "pyproject.toml", "README.md", ".agentbricks/project.toml")
# `.agentbricks/` is git-ignored (local dev state), so a bundle sync of apps/harness-runtime leaves it out (measured
# 2026-12-16: deployed publish Job → "runtime source missing: …/.agentbricks/project.toml"). Only project.toml is
# needed and its content is fixed by the template → rendered when absent (deploy-*.json state is never shipped).
PROJECT_TOML = 'schema_version = 1\nframework = "langgraph"\ntemplate = "agent-langgraph"\n'
RENDERED = {".agentbricks/project.toml": PROJECT_TOML}
VENDOR = {"agent_spec": "packages/agent-spec/src/agent_spec", "harness": "packages/harness/src/harness"}
SKIP = {"__pycache__", ".pytest_cache", ".venv", "tests_studio"}
# same user scopes as the shared runtime (shell → app call gets shell scopes ∩ app scopes, POC-01)
USER_SCOPES = ["ai-gateway", "genie", "sql", "serving.serving-endpoints", "vectorsearch.vector-search-indexes",
               "mcp.functions"]


@dataclass
class AppConfig:
    deployment: str
    experiment_name: str  # UC-linked experiment of this agent (traces → agt_<project>.<agent>_otel_*)
    experiment_id: str
    catalog: str
    platform_schema: str
    agent_id: str
    memory: bool = False  # Spec memory.long_term != off → own memory store
    admins: list[str] = field(default_factory=list)
    user_scopes: list[str] = field(default_factory=lambda: list(USER_SCOPES))
    pip_index: str = "https://pypi.org/simple/"

    @property
    def app(self) -> str:
        return app_name(self.deployment)


def _q(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)


def agent_toml(c: AppConfig) -> str:
    s = store_names(c.deployment)
    lines = ["schema_version = 1", "",
             f"# Agent Studio — dedicated app of agent {c.agent_id} (one pinned plan, built by agent_publish)",
             "[agent]", 'framework = "langgraph"', 'server = "agentbricks"', f"deployment_name = {_q(c.deployment)}", "",
             "[session_store]", f"name = {_q(s['sessions'])}", ""]
    if c.memory:
        lines += ["[memory_store]", f"name = {_q(s['memory'])}", ""]
    lines += ["[tracing]", f"experiment_name = {_q(c.experiment_name)}", "",
              "[auth.user]", "required = true",
              "additional_api_scopes = [" + ", ".join(_q(x) for x in c.user_scopes) + "]", ""]
    return "\n".join(lines)


def app_yaml(c: AppConfig) -> str:
    env = [("AS_CATALOG", c.catalog), ("AS_PLATFORM_SCHEMA", c.platform_schema), ("AS_RUNTIME_ID", c.app),
           ("AS_PINNED_PLAN", PLAN_REL), ("AS_PINNED_AGENT_ID", c.agent_id), ("AS_AUTHZ", "app_acl"),
           ("AS_TRACE_EXPERIMENT_ID", c.experiment_id), ("AS_RUNTIME_ADMINS", ",".join(c.admins)),
           # tracing on even if agentbricks' best-effort experiment wiring fails in the Job (measured 2026-12-11:
           # no MLFLOW_EXPERIMENT_ID → configure_tracing stays off → no-op spans); same values agentbricks would set
           ("MLFLOW_TRACKING_URI", "databricks"), ("MLFLOW_EXPERIMENT_ID", c.experiment_id), ("PIP_INDEX_URL", c.pip_index), ("UV_INDEX_URL", c.pip_index),
           ("UV_DEFAULT_INDEX", c.pip_index)]
    out = ["command:", "- uv", "- run", "- start-server", "env:"]
    for k, v in env:
        out += [f"- name: {k}", f"  value: {_q(str(v))}"]
    return "\n".join(out) + "\n"


def _copy(src: Path, dst: Path) -> None:
    if src.is_dir():
        shutil.copytree(src, dst, ignore=lambda d, names: [n for n in names if n in SKIP or n.endswith(".pyc")],
                        dirs_exist_ok=True)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)


def build_project(dest: str | os.PathLike, *, repo_root: str | os.PathLike, plan: dict, config: AppConfig) -> dict:
    """Write the project into ``dest`` (recreated). Returns a manifest of what went in."""
    dest, root = Path(dest), Path(repo_root)
    rt = root / "apps" / "harness-runtime"
    if plan.get("agent_id") != config.agent_id:
        raise ValueError("plan agent_id differs from the app's agent")
    if plan.get("runtime_id") != config.app:
        raise ValueError(f"plan runtime_id must be the app name {config.app}")
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    copied = []
    for item in RUNTIME_ITEMS:
        if not (rt / item).exists():
            if item in RENDERED:
                (dest / item).parent.mkdir(parents=True, exist_ok=True)
                (dest / item).write_text(RENDERED[item])
                copied.append(item)
                continue
            raise FileNotFoundError(f"runtime source missing: {rt / item}")
        _copy(rt / item, dest / item)
        copied.append(item)
    for name, rel in VENDOR.items():
        _copy(root / rel, dest / "vendor" / name)
    (dest / "studio").mkdir(exist_ok=True)
    (dest / PLAN_REL).write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding="utf-8")
    (dest / "agent.toml").write_text(agent_toml(config), encoding="utf-8")
    (dest / "app.yaml").write_text(app_yaml(config), encoding="utf-8")
    return {"app": config.app, "deployment": config.deployment, "copied": copied, "vendor": sorted(VENDOR),
            "plan": PLAN_REL, "memory_store": store_names(config.deployment)["memory"] if config.memory else None}
