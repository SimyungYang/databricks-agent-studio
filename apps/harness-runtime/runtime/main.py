"""Agent Studio shared harness runtime — DurableAgentServer + studio routes."""

import asyncio
import os
import sys
from pathlib import Path

# Shared packages (agent_spec · harness) are vendored next to the app by scripts/build_runtime.sh.
_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT / "vendor"))

import uvicorn  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from fastapi import Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from databricks_agentkit import DurableAgentServer  # noqa: E402
from databricks_agentkit.langgraph import configure_tracing  # noqa: E402
from runtime.adapter import invoke, recover  # noqa: E402
from runtime.feedback import FeedbackError, log_user_feedback  # noqa: E402

load_dotenv(dotenv_path=_ROOT / ".env", override=False)
configure_tracing()

app = DurableAgentServer()
app.invoke(invoke)
app.recover(recover)


def _email(request: Request) -> str | None:
    return request.headers.get("x-forwarded-email") or request.headers.get("x-forwarded-user")


def _is_admin(email: str | None) -> bool:
    admins = {a.strip().lower() for a in os.environ.get("AS_RUNTIME_ADMINS", "").split(",") if a.strip()}
    return bool(email) and (not admins or email.lower() in admins)


@app.get("/whoami")
async def whoami(request: Request):
    """Diagnostics (POC-01): identity the runtime received. Never echoes the token."""
    info = {"email": _email(request), "has_user_token": bool(request.headers.get("x-forwarded-access-token")),
            "runtime_id": os.environ.get("AS_RUNTIME_ID", "rt-std-a")}
    tok = request.headers.get("x-forwarded-access-token")
    if tok and os.environ.get("DATABRICKS_HOST"):
        from databricks.sdk import WorkspaceClient

        host = os.environ["DATABRICKS_HOST"]
        host = host if host.startswith("http") else f"https://{host}"
        try:
            me = await asyncio.to_thread(WorkspaceClient(host=host, token=tok, auth_type="pat").current_user.me)
            info["user_name"] = me.user_name
            info["groups"] = sorted(g.display for g in (me.groups or []) if g.display)
        except Exception as e:  # noqa: BLE001
            info["user_error"] = type(e).__name__
    return info


@app.get("/admin/placements")
async def admin_placements(request: Request):
    from agent.studio import services

    if not _is_admin(_email(request)):
        return JSONResponse({"error": {"code": "FORBIDDEN"}}, status_code=403)
    return {"cached": services().store.cached()}


@app.post("/admin/reload")
async def admin_reload(request: Request):
    from agent.studio import services

    if not _is_admin(_email(request)):
        return JSONResponse({"error": {"code": "FORBIDDEN"}}, status_code=403)
    body = await request.json() if request.headers.get("content-length") not in (None, "0") else {}
    services().store.invalidate(body.get("agent_id") if isinstance(body, dict) else None)
    return {"ok": True}


@app.post("/feedback")
async def feedback(request: Request):
    import mlflow

    body = await request.json()
    try:
        res = await asyncio.to_thread(log_user_feedback, body if isinstance(body, dict) else {}, _email(request),
                                      get_trace=mlflow.get_trace, log_feedback=mlflow.log_feedback)
    except FeedbackError as e:
        return JSONResponse({"error": {"code": e.code, "message": str(e)}}, status_code=e.status)
    return res


def main() -> None:
    uvicorn.run("runtime.main:app", host="0.0.0.0", port=int(os.getenv("DATABRICKS_APP_PORT", os.getenv("PORT", "8000"))))
