"""Agent Studio shell app — FastAPI (module routers under /api/<module>) + built React SPA.

Start order (lifespan): settings → Lakebase token provider → migrations (advisory lock, app SP owns the
schemas) → async engine + token refresher → state → reconciler (now + every 60 s). No work at import time.
"""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.errors import Problem, problem_handler

log = logging.getLogger("agent_studio.shell")
ROOT = Path(__file__).resolve().parent.parent  # dist_app/ (or apps/shell/ in dev)
STATIC = Path(os.environ.get("AS_STATIC_DIR", ROOT / "static"))


def discover_routers() -> list:
    """Extension rule: every ``backend/modules/<name>.py`` (or package) exposing ``router`` is mounted —
    adding a file is enough. Order: core first, then alphabetical (stable OpenAPI)."""
    import importlib
    import pkgutil

    import backend.modules as pkg

    names = sorted(m.name for m in pkgutil.iter_modules(pkg.__path__) if not m.name.startswith("_"))
    names = (["core"] if "core" in names else []) + [n for n in names if n != "core"]
    routers = []
    for n in names:
        mod = importlib.import_module(f"backend.modules.{n}")
        if getattr(mod, "router", None) is not None:
            routers.append(mod.router)
    return routers


def load_skills_catalog(skills_dir: Path, catalog: str, schema: str) -> list[dict]:
    """Platform standard skills (shipped with the app; UC Skills is where they are published)."""
    import yaml

    def parse_frontmatter(text: str) -> dict:
        return yaml.safe_load(text.split("---", 2)[1]) if text.startswith("---") else {}

    out = []
    for d in sorted(skills_dir.glob("*/SKILL.md")) if skills_dir.exists() else []:
        meta = parse_frontmatter(d.read_text(encoding="utf-8"))
        md = meta.get("metadata") or {}
        out.append({"name": meta.get("name"), "ref": f"{catalog}.{schema}.{meta.get('name')}",
                    "description": (meta.get("description") or "").strip(), "scope": "standard",
                    "risk": md.get("agentstudio.risk", "read"), "version": md.get("agentstudio.version"),
                    "owner_group": md.get("agentstudio.owner_group"), "status": "certified",
                    "category": md.get("agentstudio.category")})
    return out


def _resolve_runtime_url(settings) -> str:
    if settings.runtime_url:
        return settings.runtime_url
    try:
        from databricks.sdk import WorkspaceClient

        return WorkspaceClient().apps.get(settings.runtime_app).url or ""
    except Exception as e:  # noqa: BLE001
        log.warning("runtime url not resolvable (%s) — set AS_RUNTIME_URL", type(e).__name__)
        return ""


def _trace_reader():
    def read(trace_id: str):
        import mlflow

        mlflow.set_tracking_uri("databricks")
        return mlflow.get_trace(trace_id)

    return read


def _pg_params(settings, w):
    """App resource ``postgres`` injects PG* env; fall back to the endpoint + app SP identity if absent."""
    from platform_core.db import PgParams

    if os.environ.get("PGHOST") and os.environ.get("PGUSER"):
        return PgParams.from_env()
    ep = w.postgres.get_endpoint(name=settings.lakebase_endpoint)
    user = os.environ.get("PGUSER") or os.environ.get("DATABRICKS_CLIENT_ID") or w.current_user.me().user_name
    return PgParams(host=ep.status.hosts.host, user=user, database=os.environ.get("PGDATABASE", "databricks_postgres"))


async def build_state():
    from databricks.sdk import WorkspaceClient

    from agent_spec import load_templates
    from backend.deps import obo_groups
    from backend.runtime_client import make_runtime_client
    from backend.state import AppState
    from platform_core.config import Settings
    from platform_core.db import TokenProvider, make_async_engine, make_sync_engine, workspace_token_issuer
    from platform_core.jobs import JobsGateway
    from platform_core.migrations import upgrade_head

    settings = Settings()
    w = WorkspaceClient()  # app SP
    tokens = TokenProvider(workspace_token_issuer(settings.lakebase_endpoint, w), refresh_s=settings.token_refresh_s)
    params = _pg_params(settings, w)
    sync_engine = make_sync_engine(params, tokens)
    rev = await asyncio.to_thread(upgrade_head, sync_engine)
    sync_engine.dispose()
    engine = make_async_engine(params, tokens)
    runtime_url = await asyncio.to_thread(_resolve_runtime_url, settings)
    state = AppState(settings=settings, engine=engine, jobs=JobsGateway(w),
                     runtime=make_runtime_client(settings.runtime_mode, runtime_url),
                     templates=load_templates(ROOT / "templates"),
                     skills_catalog=load_skills_catalog(ROOT / "skills_std", settings.catalog, settings.platform_schema),
                     group_resolver=obo_groups, trace_reader=_trace_reader())
    state.started.update({"migration": rev, "runtime_url": runtime_url})
    return state, tokens


@asynccontextmanager
async def lifespan(app: FastAPI):
    from backend import reconcile
    from backend.state import set_state

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    state, tokens = await build_state()
    set_state(state)
    tasks = [asyncio.create_task(tokens.refresher()),
             asyncio.create_task(reconcile.reconcile_loop(state, float(os.environ.get("AS_RECONCILE_S", "60"))))]
    log.info("shell started: migration=%s runtime=%s", state.started.get("migration"), state.started.get("runtime_url"))
    try:
        yield
    finally:
        for t in tasks:
            t.cancel()
        await state.engine.dispose()
        set_state(None)


def create_app(*, with_lifespan: bool = True) -> FastAPI:
    app = FastAPI(title="Agent Studio", lifespan=lifespan if with_lifespan else None,
                  docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.add_exception_handler(Problem, problem_handler)
    for r in discover_routers():
        app.include_router(r)

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):  # problem+json, no stack traces to the client
        log.exception("unhandled error on %s", request.url.path)
        return JSONResponse({"type": "/problems/internal", "title": "서버 오류", "code": "INTERNAL",
                             "status": 500, "detail": type(exc).__name__}, status_code=500,
                            media_type="application/problem+json")

    if (STATIC / "assets").exists():
        app.mount("/assets", StaticFiles(directory=STATIC / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str):
        if path.startswith("api/"):
            return JSONResponse({"code": "NOT_FOUND", "title": "없는 API"}, status_code=404,
                                media_type="application/problem+json")
        f = STATIC / path
        if path and f.is_file() and STATIC in f.resolve().parents:
            return FileResponse(f)
        index = STATIC / "index.html"
        if index.exists():
            return FileResponse(index, headers={"Cache-Control": "no-cache"})
        return JSONResponse({"detail": "frontend not built"}, status_code=503)

    return app


app = create_app()


def main() -> None:
    import uvicorn

    uvicorn.run("backend.app:app", host="0.0.0.0", port=int(os.environ.get("DATABRICKS_APP_PORT", "8000")))
