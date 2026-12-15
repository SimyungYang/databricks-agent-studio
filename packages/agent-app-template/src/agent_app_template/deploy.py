"""``agentbricks deploy`` from a serverless Job (PoC-02 rules) — shared by agent_publish and authoring_scaffold.

- the serverless image ships a blocking ``databricks`` shim → download the real CLI for this CPU, first on PATH
- the Job identity token goes to the CLI subprocesses via env (never printed)
- ``deploy --no-wait`` then ``deployments wait`` (exit 75 = still deploying); idempotent: fixed app · store names
"""

from __future__ import annotations

import io
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable

CLI_VER = "1.30.0"
STILL_DEPLOYING = 75


class DeployError(RuntimeError):
    def __init__(self, step: str, msg: str):
        super().__init__(msg)
        self.step = step


def _log(*a) -> None:
    print("[agent-app]", *a, flush=True)


def auth_env(workspace_client=None) -> dict:
    from databricks.sdk import WorkspaceClient

    cfg = (workspace_client or WorkspaceClient()).config
    bearer = cfg.authenticate()["Authorization"].split(" ", 1)[1]
    env = {k: v for k, v in os.environ.items() if not k.startswith("DATABRICKS_")}
    env.update({"DATABRICKS_HOST": cfg.host, "DATABRICKS_TOKEN": bearer, "AGENTBRICKS_DISABLE_AGENT_HINT": "1",
                "MLFLOW_DISABLE_AGENT_HINT": "1"})
    return env


def cli_arch(machine: str | None = None) -> str:
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}[(machine or platform.machine()).lower()]


def ensure_databricks_cli(env: dict, work: str, version: str = CLI_VER) -> str:
    d = f"{work}/bin"
    p = f"{d}/databricks"
    if not os.path.exists(p):
        import urllib.request

        url = (f"https://github.com/databricks/cli/releases/download/v{version}/"
               f"databricks_cli_{version}_linux_{cli_arch()}.zip")
        data = urllib.request.urlopen(url, timeout=120).read()
        os.makedirs(d, exist_ok=True)
        zipfile.ZipFile(io.BytesIO(data)).extract("databricks", d)
        os.chmod(p, os.stat(p).st_mode | stat.S_IEXEC)
    env["PATH"] = d + os.pathsep + env.get("PATH", "")
    if shutil.which("databricks", path=env["PATH"]) != p:
        raise DeployError("cli", "databricks CLI still resolves to the shim")
    return p


def agentbricks() -> str:
    return shutil.which("agentbricks") or os.path.join(os.path.dirname(sys.executable), "agentbricks")


def run(step: str, cmd: list[str], env: dict, cwd: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    _log(step, "$", " ".join(cmd))
    t = time.time()
    r = subprocess.run(cmd, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL, cwd=cwd)
    _log(f"{step} exit={r.returncode} ({time.time() - t:.1f}s)")
    print((r.stdout + r.stderr)[-2500:], flush=True)
    if check and r.returncode != 0:
        raise DeployError(step, (r.stdout + r.stderr)[-600:])
    return r


def deploy_args(name: str, src: str, *, instances: int | None = None) -> list[str]:
    a = ["-o", "json", "deploy", name, "--no-wait", "--source", src, "--allow-user-scope-update"]
    if instances:
        a += ["--instances", str(instances)]
    return a


def deploy(src: str, name: str, env: dict, *, timeout_s: int = 1500, instances: int | None = None,
           runner: Callable[..., subprocess.CompletedProcess] = run, sleep=time.sleep) -> dict:
    """Deploy ``src`` as ``agent-bricks-<name>`` and wait until it answers. Returns the deploy result JSON (best effort)."""
    ab = agentbricks()
    app = f"agent-bricks-{name}"
    runner("deploy", [ab, *deploy_args(name, src, instances=instances)], env)
    t = time.time()
    while True:
        r = runner("deploy:wait", [ab, "-o", "json", "deployments", "wait", app, "--source", src], env, check=False)
        if r.returncode == 0:
            break
        if r.returncode != STILL_DEPLOYING:
            raise DeployError("deploy", (r.stdout + r.stderr)[-600:])
        if time.time() - t > timeout_s:
            raise DeployError("deploy", f"deployments wait timed out ({timeout_s // 60} min)")
        sleep(5)
    out: dict = {"app_name": app, "seconds": round(time.time() - t)}
    state = os.path.join(src, ".agentbricks", f"deploy-{app}.json")
    if os.path.exists(state):  # CLI deploy record: url · stores · trace grants (no secrets)
        try:
            res = json.load(open(state, encoding="utf-8")).get("result") or {}
            out.update({k: res.get(k) for k in ("url", "memory_store", "session_store", "trace_experiment_id",
                                                "uc_trace_tables", "trace_grant", "store_grant", "trace_grant_error",
                                                "store_grant_error", "trace_setup_error")})
        except (OSError, ValueError):
            pass
    return out
