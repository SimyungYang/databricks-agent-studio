"""Real Lakebase integration test (POC-25 shortened): migrations + token rotation on a dev branch.

Runs only when AS_IT_LAKEBASE=1. Uses the local CLI profile identity on the dev branch
(never the production branch — the shell app SP must own production schemas).

  AS_IT_LAKEBASE=1 DATABRICKS_CONFIG_PROFILE=<your-profile> \
  AS_IT_PG_ENDPOINT=projects/agent-studio/branches/dev-slice/endpoints/primary \
  .venv311/bin/python -m pytest tests/integration/test_lakebase.py -s
"""

import asyncio
import os
import time

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_LAKEBASE") != "1", reason="real Lakebase test")

ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")


def _params():
    from databricks.sdk import WorkspaceClient

    from platform_core.db import PgParams

    w = WorkspaceClient()
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    return w, PgParams(host=ep.status.hosts.host, user=w.current_user.me().user_name,
                       database="databricks_postgres")


def test_migrations_upgrade_head_is_idempotent():
    from platform_core.db import TokenProvider, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head

    w, p = _params()
    tp = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    eng = make_sync_engine(p, tp)
    first = upgrade_head(eng)
    assert first and upgrade_head(eng) == first  # all heads applied; second run is a no-op
    with eng.connect() as c:
        n = c.execute(text("SELECT count(*) FROM information_schema.tables WHERE table_schema IN "
                           "('core','console','builder','skills','hub')")).scalar_one()
    assert n >= 12


def test_token_rotation_new_connections_use_fresh_token():
    """Refresh every 3 s for ~20 s while querying; forced pool churn makes every query reconnect."""
    from sqlalchemy.pool import NullPool

    from platform_core.db import TokenProvider, make_async_engine, workspace_token_issuer

    w, p = _params()
    tp = TokenProvider(workspace_token_issuer(ENDPOINT, w), refresh_s=3)

    async def run():
        # NullPool → every query opens a new physical connection, so each one exercises do_connect
        eng = make_async_engine(p, tp, poolclass=NullPool, pool_size=None, max_overflow=None)
        refresher = asyncio.create_task(tp.refresher())
        errors, ok = 0, 0
        t0 = time.monotonic()
        while time.monotonic() - t0 < 20:
            try:
                async with eng.connect() as c:
                    assert (await c.execute(text("SELECT 1"))).scalar_one() == 1
                ok += 1
            except Exception as e:  # noqa: BLE001
                errors += 1
                print("query error:", type(e).__name__, str(e)[:200])
            await asyncio.sleep(0.5)
        refresher.cancel()
        await eng.dispose()
        return ok, errors

    ok, errors = asyncio.run(run())
    print(f"queries ok={ok} errors={errors} tokens_issued={tp.issue_count}")
    assert errors == 0 and ok >= 8 and tp.issue_count >= 4
