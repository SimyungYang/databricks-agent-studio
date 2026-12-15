"""Local shell for track F checks (T190F) — real MLflow · UC · SQL · Jobs with the local identity, Lakebase dev-slice.

Not a test (no ``test_`` prefix). Run:
  DATABRICKS_CONFIG_PROFILE=<your-profile> AS_DASH_SCHEMA=agt_zz_test AS_STATIC_DIR=/tmp/t190f/dist \\
    .venv311/bin/python apps/shell/tests/dev_local_f.py --port 8016

- Mirrors the published regs-helper (hr-regs) into dev-slice (production Lakebase is owned by the shell SP)
- Every request gets ``X-Forwarded-Email`` / ``X-Forwarded-Access-Token`` of the local identity (SDK default auth,
  refreshed per request, never printed) — the same headers Databricks Apps adds in production
- Jobs run as ``runs/submit`` from the staged copy (bundle deploy is track A only), like test_quality_live
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")
RUNTIME = os.environ.get("AS_RUNTIME_URL", "https://agent-bricks-agent-studio-rt-<workspace-id>.aws.databricksapps.com")
HR = {"id": "01a26035-0000-7000-8000-00000000f190", "key": "hr-regs"}  # dev-slice mirror id (not production)
REGS = {"id": "01a26035-735b-7c51-8715-b424d8465434", "name": "regs-helper", "display_name": "사내 규정 · 인사 헬프데스크",
        "experiment_id": "2350625021138335"}
REGS_V = {"id": "01a26035-0000-7000-8000-0000000f1902", "semver": "0.2.0"}


def mirror(sync, me: str) -> None:
    from sqlalchemy import select
    from sqlalchemy.dialects.postgresql import insert

    from platform_core.schema import agent_versions, agents, projects

    with sync.begin() as c:
        pid = c.execute(select(projects.c.id).where(projects.c.key == HR["key"])).scalar()
        if pid is None:
            c.execute(insert(projects).values(id=HR["id"], key=HR["key"], name="공통 헬프데스크", purpose="T190F 실측 사본",
                                              owner_email=me, data_class="internal", status="active", created_by=me))
            pid = HR["id"]
        c.execute(insert(agents).values(id=REGS["id"], project_id=pid, name=REGS["name"], display_name=REGS["display_name"],
                                        experiment_id=REGS["experiment_id"], hub_status="listed", created_by=me)
                  .on_conflict_do_nothing())
        compiled = {"prompt": {"name": "agent_studio.agt_hr_regs.regs_helper_system", "version": 1}}
        ins = insert(agent_versions).values(id=REGS_V["id"], agent_id=REGS["id"], semver=REGS_V["semver"], spec={},
                                            spec_hash="7a99332b0afed429", status="published", created_by=me, compiled=compiled)
        c.execute(ins.on_conflict_do_update(index_elements=["id"], set_={"compiled": compiled}))


class Identity:
    """ASGI middleware: add the Apps identity headers from the local SDK identity."""

    def __init__(self, app, w, me):
        import threading

        self.app, self.w, self.me = app, w, me
        self._tok, self._at, self._lock = None, 0.0, threading.Lock()

    def token(self) -> str:
        """Cached 5 min — concurrent CLI token refreshes race on the token cache (exit status 45)."""
        import time

        with self._lock:
            if not self._tok or time.time() - self._at > 300:
                self._tok, self._at = self.w.config.authenticate()["Authorization"].split(" ", 1)[1], time.time()
            return self._tok

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/api/"):
            tok = self.token()
            hs = [(k, v) for k, v in scope["headers"] if k not in (b"x-forwarded-email", b"x-forwarded-access-token")]
            scope = {**scope, "headers": hs + [(b"x-forwarded-email", self.me.encode()),
                                               (b"x-forwarded-access-token", tok.encode())]}
        await self.app(scope, receive, send)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8016)
    a = ap.parse_args()
    os.environ.setdefault("MLFLOW_TRACKING_URI", "databricks")
    import uvicorn
    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import create_app, load_skills_catalog
    from backend.runtime_client import RemoteRuntimeClient
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head
    from tests.test_quality_live import SubmitJobs

    w = WorkspaceClient()
    me = w.current_user.me().user_name
    os.environ.setdefault("DATABRICKS_HOST", w.config.host)
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=me, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    sync = make_sync_engine(params, tokens)
    upgrade_head(sync)
    mirror(sync, me)
    sync.dispose()
    for k, v in {"AS_QUALITY_EVALUATOR_JOB_ID": "71", "AS_QUALITY_MONITOR_JOB_ID": "72",
                 "AS_QUALITY_SCAN_JOB_ID": "73", "AS_QUALITY_ALIGN_JOB_ID": "74"}.items():
        os.environ.setdefault(k, v)
    repo_root = ROOT.parents[1]

    async def groups(c):
        return frozenset({"admins"})

    state = AppState(settings=Settings(), engine=make_async_engine(params, tokens, pool_size=4, max_overflow=4),
                     jobs=SubmitJobs(w), runtime=RemoteRuntimeClient(RUNTIME, timeout_s=300),
                     templates=load_templates(repo_root / "templates"),
                     skills_catalog=load_skills_catalog(repo_root / "skills_std", "c", "agent_platform"),
                     group_resolver=groups, trace_reader=None)
    set_state(state)
    uvicorn.run(Identity(create_app(with_lifespan=False), w, me), host="127.0.0.1", port=a.port, log_level="info")


if __name__ == "__main__":
    main()
