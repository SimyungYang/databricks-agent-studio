"""Spec tool ``kind: sandbox`` on the shared runtime — wires ``harness.workspace_tool`` into ``runner.build_tools``.

| piece        | rule                                                                                         |
|--------------|----------------------------------------------------------------------------------------------|
| folder       | ``/Volumes/<AS_CATALOG>/<AS_PROJECT_SCHEMA_PREFIX><project>/knowledge/_sessions/<user>/<session>`` |
|              | — the raw conversation id, so the shell drawer (``/api/playground/workspace``) reads the same folder |
| identity     | the request user's OBO client (sandbox MCP · Files API), never the runtime SP                 |
| approval     | Spec ``approval: ask`` (R06 adds it to ``risk: write``) gates ``workspace_run`` · ``workspace_write`` |
| sub-agents   | no workspace (no user email / session on the depth-1 path)                                    |
"""

from __future__ import annotations

import os
from typing import Any

from harness.workspace_tool import WorkspaceSession, build_workspace_tools, for_user_client, session_dir

KIND = "sandbox"
GATED = ("workspace_run", "workspace_write")  # change something (code · files); files · read stay free


def sandbox_tool(plan) -> dict[str, Any] | None:
    return next((t for t in plan.tools if t.get("kind") == KIND), None)


def folder(project_key: str, user_email: str, session_id: str) -> str:
    catalog = os.environ.get("AS_CATALOG", "agent_studio")
    prefix = os.environ.get("AS_PROJECT_SCHEMA_PREFIX", "agt_")
    return session_dir(catalog, f"{prefix}{project_key.replace('-', '_')}", user_email, session_id)


def session_for(plan, user_client, user_email: str, session_id: str) -> WorkspaceSession | None:
    """The conversation's workspace, or None when the Spec has no sandbox tool or the turn has no user/session."""
    if sandbox_tool(plan) is None or not user_email or not session_id:
        return None
    return for_user_client(user_client, folder(plan.project_key, user_email, session_id), session_id)


async def langchain_tools(plan, user_client, user_email: str, session_id: str) -> list:
    ws = session_for(plan, user_client, user_email, session_id)
    return await build_workspace_tools(ws) if ws is not None else []


def gated_names(tool: dict[str, Any]) -> list[str]:
    """Model tool names behind a sandbox Spec tool that pause for approval (the Spec id is not a model tool name)."""
    return list(GATED) if tool.get("kind") == KIND else []
