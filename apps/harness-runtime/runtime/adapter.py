"""Agent Bricks invocation hooks for the Agent Studio shared harness runtime.

Request contract (plan 6.3): top-level ``id`` · ``session_id`` · ``stream`` · ``background``; inside ``input``:
``{"agent_ref": "<agent_id>@<semver>", "messages": [...], "channel": "hub-chat"}``.
The output carries ``trace_id`` so the shell can attach feedback to the same trace.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from langchain.messages import AIMessageChunk

from agent.studio import StudioError, run_studio_turn
from databricks_agentkit import InvocationContext
from databricks_agentkit.langgraph.messages import delta_contents, message_items
from databricks_agentkit.runtime.auth import AuthError
from harness.runner import TurnResult


def _payload(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AuthError("INVALID_INPUT", "input must be an object with agent_ref and messages", 400)
    if value.get("resume") is not None:  # HITL: same session_id, new invocation id
        if not isinstance(value["resume"], dict):
            raise AuthError("INVALID_INPUT", "input.resume must be an object", 400)
        value.setdefault("messages", [])
        return value
    messages = value.get("messages")
    if not isinstance(messages, list) or not messages:
        raise AuthError("INVALID_INPUT", "input.messages must be a non-empty list", 400)
    return value


async def invoke(value: Any, context: InvocationContext) -> dict:
    payload = _payload(value)
    auth = getattr(context, "request_auth", None)
    if auth is None:
        raise AuthError("MCP_USER_AUTH_REQUIRED", "request-user authentication is required", 401)
    session_id = context.session_id or context.invocation_id
    result = TurnResult()
    outputs: list[dict] = []
    try:
        async for event in _serialize(run_studio_turn(
                agent_ref=payload.get("agent_ref", ""), messages=payload["messages"], session_id=session_id,
                workspace_client_for=auth.client_for, channel=str(payload.get("channel", "hub-chat")),
                result=result, resume=payload.get("resume"))):
            await context.emit(event)
            if event.get("type") == "message":
                outputs.append(event)
    except StudioError as e:
        raise AuthError(e.code, str(e), e.status) from None
    for it in result.interrupts:
        await context.emit({"type": "interrupt", "id": it["id"], "value": it["value"]})
    meta = {"type": "trace", "trace_id": result.trace_id, "agent_ref": payload.get("agent_ref"),
            "status": result.status}
    await context.emit(meta)
    # NB: the transport's outer status is always "completed" — clients must read output.status (POC-10)
    return {"output": [e["message"] for e in outputs], "status": result.status, "trace_id": result.trace_id,
            "answer": result.answer, "agent_ref": payload.get("agent_ref"), "interrupts": result.interrupts}


async def recover(value: Any, context: InvocationContext) -> dict:
    # every studio tool runs with the request user's credential → no background recovery (plan R9)
    raise AuthError("MCP_USER_AUTH_BACKGROUND_UNSUPPORTED",
                    "Request-user invocations cannot be recovered in the background.", 400)


async def _serialize(stream: AsyncIterator[Any]) -> AsyncGenerator[dict, None]:
    async for mode, payload in stream:
        if mode == "updates":
            for node_data in (payload or {}).values():
                messages = node_data.get("messages", []) if isinstance(node_data, dict) else []
                for message in messages:
                    for item in message_items(message):
                        yield {"type": "message", "message": item}
        elif mode == "messages":
            try:
                chunk = payload[0]
                if isinstance(chunk, AIMessageChunk):
                    for content in delta_contents(chunk.content):
                        yield {"type": "delta", "content": content, "id": chunk.id}
            except (KeyError, IndexError, TypeError):
                continue
