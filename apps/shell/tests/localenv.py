"""Local shell against the real workspace (T190E) — shared by the live test and the local server for UI checks.

The shell app runs in-process on the dev-slice Lakebase branch; the "user" is the CLI profile identity (SDK default
auth — the header is built in memory by the SDK, never printed or stored). Jobs are not started here.

Local server (vite dev proxies /api to :8000):
    DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python apps/shell/tests/localenv.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[3]
sys.path.insert(0, str(HERE.parents[1]))
ENDPOINT = os.environ.get("AS_IT_PG_ENDPOINT", "projects/agent-studio/branches/dev-slice/endpoints/primary")


def build(*, admin: bool = True):
    """→ (app, state, w, me, auth_header_fn)."""
    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.app import create_app, load_skills_catalog
    from backend.state import AppState, set_state
    from platform_core.config import Settings
    from platform_core.db import PgParams, TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.migrations import upgrade_head

    w = WorkspaceClient()
    me = w.current_user.me().user_name
    os.environ.setdefault("DATABRICKS_HOST", w.config.host)
    ep = w.postgres.get_endpoint(name=ENDPOINT)
    params = PgParams(host=ep.status.hosts.host, user=me, database="databricks_postgres")
    tokens = TokenProvider(workspace_token_issuer(ENDPOINT, w))
    upgrade_head(make_sync_engine(params, tokens))
    settings = Settings()

    async def groups(c):
        return frozenset({settings.admin_group}) if admin else frozenset()

    state = AppState(settings=settings, engine=None, jobs=None, runtime=None,
                     templates=load_templates(REPO / "templates"),
                     skills_catalog=load_skills_catalog(REPO / "skills_std", settings.catalog, settings.platform_schema),
                     group_resolver=groups, trace_reader=lambda t: None)
    state.engine = make_async_engine(params, tokens, pool_size=2, max_overflow=2)
    set_state(state)

    def user_token() -> str:
        h = w.config.authenticate()  # SDK default auth (CLI profile) — refreshed by the SDK
        return h["Authorization"].split(" ", 1)[1]

    return create_app(with_lifespan=False), state, w, me, user_token


async def ensure_project(state, me: str, key: str = "zz-test") -> dict:
    """dev-slice mirror of the real test project (schema ``agt_<key>`` exists in UC)."""
    from backend import repo

    async with state.engine.begin() as conn:
        p = await repo.get_project(conn, key)
        if p is None:
            p = await repo.create_project(conn, key=key, name="zz 시험", purpose="e2e", owner_email=me,
                                          data_class="internal", created_by=me, approver_group="admins")
        await repo.set_project_status(conn, p["id"], "active", uc_schema=f"{state.settings.catalog}.{state.settings.project_schema(key)}")
        return await repo.get_project(conn, key)


def serve(port: int = 8000) -> None:
    import asyncio

    import uvicorn
    from starlette.middleware.base import BaseHTTPMiddleware

    app, state, w, me, user_token = build()
    async def prep():
        await ensure_project(state, me)
        await state.engine.dispose()  # pooled connections belong to this loop — uvicorn opens its own

    asyncio.run(prep())

    class AsUser(BaseHTTPMiddleware):  # Databricks Apps puts these headers on every request
        async def dispatch(self, request, call_next):
            h = request.scope["headers"]
            names = {k for k, _ in h}
            if b"x-forwarded-email" not in names:
                h.append((b"x-forwarded-email", me.encode()))
            if b"x-forwarded-access-token" not in names:
                h.append((b"x-forwarded-access-token", user_token().encode()))
            return await call_next(request)

    app.add_middleware(AsUser)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")


if __name__ == "__main__":
    serve(int(os.environ.get("PORT", "8000")))
