"""Shell → shared harness runtime call path (plan 6.3 · 7.1, POC-01).

``RuntimeClient`` is the seam: the default ``RemoteRuntimeClient`` forwards the caller's
``x-forwarded-access-token`` as a bearer token to the runtime app (POC-01 succeeded — the runtime receives
the original user identity; scopes = shell scopes ∩ runtime scopes). ``InProcessRuntimeClient`` is the
documented fallback (runs ``packages/harness`` inside the shell) and is selected with AS_RUNTIME_MODE.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

import httpx


class RuntimeError_(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code = status, code


@dataclass
class RuntimeEvent:
    type: str  # delta | message | trace | error | done
    data: dict[str, Any]


class RuntimeClient(Protocol):
    def stream(self, *, agent_ref: str, message: str, session_id: str, user_token: str,
               channel: str = "hub-chat", resume: dict | None = None) -> AsyncIterator[RuntimeEvent]: ...

    async def feedback(self, *, trace_id: str, value: bool, comment: str | None, user_token: str) -> dict: ...

    async def whoami(self, *, user_token: str) -> dict: ...


def parse_sse(lines: list[str]) -> list[tuple[str, str]]:
    """Parse a chunk of SSE lines into (event, data) pairs (blank line = dispatch)."""
    out, event, data = [], "message", []
    for line in lines:
        if line == "":
            if data:
                out.append((event, "\n".join(data)))
            event, data = "message", []
        elif line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data.append(line[5:].lstrip())
    if data:
        out.append((event, "\n".join(data)))
    return out


def text_of_delta(content: Any) -> str:
    """Runtime delta content is either answer text (str) or a reasoning block list (ignored in the hub)."""
    return content if isinstance(content, str) else ""


class RemoteRuntimeClient:
    def __init__(self, base_url: str, *, timeout_s: float = 120.0, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout_s, connect=15.0)
        self.transport = transport

    def _client(self, token: str) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout, transport=self.transport,
                                 headers={"Authorization": f"Bearer {token}"})

    async def stream(self, *, agent_ref: str, message: str, session_id: str, user_token: str,
                     channel: str = "hub-chat", resume: dict | None = None) -> AsyncIterator[RuntimeEvent]:
        if not user_token:
            raise RuntimeError_(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
        payload: dict[str, Any] = {"agent_ref": agent_ref, "channel": channel}
        if resume is not None:  # HITL: same session_id, new invocation id (POC-10)
            payload["resume"] = resume
        else:
            payload["messages"] = [{"role": "user", "content": message}]
        body = {"id": str(uuid.uuid4()), "session_id": session_id, "stream": True, "input": payload}
        async with self._client(user_token) as c:
            async with c.stream("POST", "/api/invocations", json=body,
                                headers={"Accept": "text/event-stream"}) as r:
                if r.status_code >= 400:
                    raw = await r.aread()
                    raise _error_from(r.status_code, raw)
                buf: list[str] = []
                async for line in r.aiter_lines():
                    buf.append(line)
                    if line == "":
                        for ev, data in parse_sse(buf):
                            yield _event(ev, data)
                        buf = []
                for ev, data in parse_sse(buf):
                    yield _event(ev, data)

    async def feedback(self, *, trace_id: str, value: bool, comment: str | None, user_token: str) -> dict:
        async with self._client(user_token) as c:
            r = await c.post("/feedback", json={"trace_id": trace_id, "value": value, "comment": comment})
            if r.status_code >= 400:
                raise _error_from(r.status_code, r.content)
            return r.json()

    async def whoami(self, *, user_token: str) -> dict:
        async with self._client(user_token) as c:
            r = await c.get("/whoami")
            if r.status_code >= 400:
                raise _error_from(r.status_code, r.content)
            return r.json()


def _event(ev: str, data: str) -> RuntimeEvent:
    try:
        payload = json.loads(data)
    except json.JSONDecodeError:
        payload = {"raw": data}
    if not isinstance(payload, dict):
        payload = {"value": payload}
    return RuntimeEvent(type=payload.get("type", ev) or ev, data=payload)


def _error_from(status: int, raw: bytes) -> RuntimeError_:
    try:
        body = json.loads(raw)
        err = body.get("error") or body
        if isinstance(err, dict):
            return RuntimeError_(status, str(err.get("code", "RUNTIME_ERROR")), str(err.get("message", ""))[:500])
    except Exception:  # noqa: BLE001
        pass
    text = raw.decode("utf-8", "replace")[:300] if isinstance(raw, bytes) else str(raw)[:300]
    code = "RUNTIME_UNAUTHORIZED" if status in (401, 302) else "RUNTIME_ERROR"
    return RuntimeError_(status, code, text)


def walk_output(obj: Any) -> tuple[list[str], list[str], str | None]:
    """Assistant texts · tool names · trace id from an Agent Runtime (code app) response, tolerant of shape."""
    out: list[str] = []
    tools: list[str] = []
    trace: list[str] = []

    def walk(o: Any) -> None:
        if isinstance(o, dict):
            if o.get("type") == "function_call" and o.get("name"):
                tools.append(o["name"])
            if o.get("role") == "assistant" and isinstance(o.get("content"), str) and o["content"].strip():
                out.append(o["content"])
            if o.get("type") in ("output_text", "text") and isinstance(o.get("text"), str) and o["text"].strip():
                out.append(o["text"])
            for k, v in o.items():
                if k in ("trace_id", "mlflow_trace_id") and isinstance(v, str) and not trace:
                    trace.append(v)
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return out, tools, (trace[0] if trace else None)


class CodeAppClient:
    """Shell → an imported code agent (its own Agent Runtime app, same ``/api/invocations`` contract).

    Non-streaming call (frameworks differ in stream event shapes); the answer is replayed as one delta + trace
    event so the hub chat · turn record · feedback path is the same as for shared-runtime agents."""

    def __init__(self, base_url: str, *, timeout_s: float = 300.0, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.timeout = httpx.Timeout(timeout_s, connect=15.0)
        self.transport = transport

    async def stream(self, *, agent_ref: str, message: str, session_id: str, user_token: str,
                     channel: str = "hub-chat", resume: dict | None = None) -> AsyncIterator[RuntimeEvent]:
        if not user_token:
            raise RuntimeError_(403, "USER_TOKEN_REQUIRED", "사용자 권한 대행 토큰이 없습니다")
        if resume is not None:
            raise RuntimeError_(400, "RESUME_NOT_SUPPORTED", "가져온 코드 에이전트는 허브 승인 재개를 지원하지 않습니다")
        body = {"id": str(uuid.uuid4()), "session_id": session_id, "background": False, "stream": False,
                "input": {"messages": [{"role": "user", "content": message}]}}
        async with httpx.AsyncClient(base_url=self.base_url, timeout=self.timeout, transport=self.transport,
                                     headers={"Authorization": f"Bearer {user_token}", "X-Routing-Key": session_id}) as c:
            r = await c.post("/api/invocations", json=body)
        if r.status_code >= 400:
            raise _error_from(r.status_code, r.content)
        try:
            d = r.json()
        except json.JSONDecodeError as e:
            raise RuntimeError_(502, "RUNTIME_BAD_RESPONSE", r.text[:300]) from e
        out, _tools, trace = walk_output(d.get("output", d))
        trace = trace or walk_output(d)[2] or r.headers.get("x-mlflow-trace-id")
        if out:
            yield RuntimeEvent("delta", {"type": "delta", "content": out[-1], "id": "code-app"})
        yield RuntimeEvent("trace", {"type": "trace", "trace_id": trace, "status": d.get("status") or "completed"})

    async def feedback(self, *, trace_id: str, value: bool, comment: str | None, user_token: str) -> dict:
        raise RuntimeError_(501, "FEEDBACK_VIA_SHELL", "code apps record feedback through the shell")

    async def whoami(self, *, user_token: str) -> dict:
        return {}


class InProcessRuntimeClient:
    """Fallback if app-to-app token forwarding is unavailable (POC-01 plan b). Not shipped by default:
    it needs the harness dependencies (LangGraph) in the shell image."""

    def __init__(self) -> None:
        raise NotImplementedError("AS_RUNTIME_MODE=inprocess requires bundling packages/harness into the shell")


def make_runtime_client(mode: str, base_url: str) -> RuntimeClient:
    if mode == "inprocess":
        return InProcessRuntimeClient()  # type: ignore[return-value]
    return RemoteRuntimeClient(base_url)
