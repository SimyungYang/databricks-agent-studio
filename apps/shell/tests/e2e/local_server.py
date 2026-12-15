"""Local shell for e2e (track L): the real backend + real Databricks APIs, with the identity the app proxy would add.

  .venv311/bin/python apps/shell/tests/e2e/local_server.py            # backend :8710 + vite dev :5710
  .venv311/bin/python apps/shell/tests/e2e/local_server.py --ui none  # API only
  then  AS_E2E=local .venv311/bin/python -m pytest apps/shell/tests/e2e tests/integration/test_v3_flows.py

What it does
- env = apps/shell/app.yaml, `valueFrom` resolved from the deployed app's resources (job ids · warehouse), read-only.
- Lakebase = dev-slice branch by default (start-up runs migrations of *local* code — never point it at production).
- Every /api request gets ``X-Forwarded-Email`` + ``X-Forwarded-Access-Token`` from the CLI profile through SDK
  default auth (the token never leaves this process).
- Role simulation (local only): header ``X-E2E-As: <email>`` swaps the caller e-mail and the groups come from
  ``roles.json`` next to this file ({email: [group, …]}). The Databricks token stays the CLI user's, so this checks
  the shell's own role rules (who sees what · who may approve), not Unity Catalog permissions.
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
SHELL = HERE.parents[1]                    # apps/shell
REPO = SHELL.parents[1]
FRONT = SHELL / "frontend"
ROLES_FILE = HERE / "roles.json"
CLI = "databricks"
DEV_SLICE = "projects/agent-studio/branches/dev-slice/endpoints/primary"


def app_env(profile: str) -> dict[str, str]:
    import yaml

    spec = yaml.safe_load((SHELL / "app.yaml").read_text())
    app = json.loads(subprocess.run([CLI, "-p", profile, "apps", "get", "agent-studio-shell", "-o", "json"],
                                    capture_output=True, text=True, check=True).stdout)
    res = {}
    for r in app.get("resources") or []:
        for kind in ("job", "sql_warehouse"):
            if kind in r:
                res[r["name"]] = str(r[kind]["id"])
    out = {}
    for e in spec.get("env") or []:
        if "value" in e:
            out[e["name"]] = str(e["value"])
        elif e.get("valueFrom") in res:
            out[e["name"]] = res[e["valueFrom"]]
    return out


class Identity:
    """ASGI middleware: add the headers the Databricks Apps proxy adds (CLI user, SDK default auth)."""

    def __init__(self, app, w):
        self.app, self.w = app, w
        self.me = w.current_user.me().user_name

    def _token(self) -> str:
        h = self.w.config.authenticate()  # refreshed by the SDK when needed
        return h.get("Authorization", "").removeprefix("Bearer ").strip()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api"):
            hs = [(k, v) for k, v in scope["headers"]
                  if k not in (b"x-forwarded-email", b"x-forwarded-access-token")]
            as_ = next((v.decode() for k, v in scope["headers"] if k == b"x-e2e-as"), "")
            hs += [(b"x-forwarded-email", (as_ or self.me).encode()),
                   (b"x-forwarded-access-token", self._token().encode())]
            scope = dict(scope, headers=hs)
        await self.app(scope, receive, send)


def patch_groups(real_email: str):
    """Simulated users get the groups in roles.json; the real CLI user keeps the real OBO groups."""
    import backend.deps as deps

    real = deps.obo_groups

    async def groups(c):
        if c.email.lower() != real_email.lower():
            roles = json.loads(ROLES_FILE.read_text()) if ROLES_FILE.exists() else {}
            return frozenset(roles.get(c.email.lower(), []))
        return await real(c)

    deps.obo_groups = groups


def run_vite(port: int, api_port: int) -> subprocess.Popen:
    return subprocess.Popen(["node", str(HERE / "vite_e2e.mjs"), str(FRONT), str(port), str(api_port)], cwd=FRONT)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("AS_E2E_API_PORT", "8710")))
    ap.add_argument("--ui", choices=("vite", "none", "static"), default="vite")
    ap.add_argument("--ui-port", type=int, default=int(os.environ.get("AS_E2E_UI_PORT", "5710")))
    ap.add_argument("--pg", default=os.environ.get("AS_E2E_PG_ENDPOINT", DEV_SLICE))
    ap.add_argument("--profile", default=os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT"))
    a = ap.parse_args()
    if "production" in a.pg and os.environ.get("AS_E2E_ALLOW_PROD_PG") != "1":
        sys.exit("refusing production Lakebase (local start-up migrates) — set AS_E2E_ALLOW_PROD_PG=1 to override")

    os.environ.update(app_env(a.profile))
    os.environ.update({"DATABRICKS_CONFIG_PROFILE": a.profile, "LAKEBASE_ENDPOINT": a.pg,
                       "AS_RECONCILE_S": os.environ.get("AS_RECONCILE_S", "300")})
    if a.ui == "static":
        os.environ["AS_STATIC_DIR"] = str(FRONT / "dist")
    sys.path.insert(0, str(SHELL))  # packages are editable installs in .venv311

    import uvicorn
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=a.profile)
    os.environ.setdefault("DATABRICKS_HOST", w.config.host)  # OBO clients (user_client_from) read the host from env
    ident_user = w.current_user.me().user_name
    patch_groups(ident_user)
    import backend.app as shell_app

    shell_app.ROOT = REPO  # dev tree: templates/ · skills_std/ live at the repo root (dist_app copies them)
    app = Identity(shell_app.create_app(), w)
    vite = run_vite(a.ui_port, a.port) if a.ui == "vite" else None

    def stop(*_):
        if vite:
            vite.terminate()
        os._exit(0)

    signal.signal(signal.SIGTERM, stop)
    print(f"[e2e-local] api http://127.0.0.1:{a.port}  ui "
          f"{'http://127.0.0.1:%d' % a.ui_port if vite else ('http://127.0.0.1:%d' % a.port if a.ui == 'static' else '-')}"
          f"  user {ident_user}  pg {a.pg}", flush=True)
    try:
        uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")
    finally:
        if vite:
            vite.terminate()


if __name__ == "__main__":
    threading.current_thread().name = "e2e-local"
    main()
