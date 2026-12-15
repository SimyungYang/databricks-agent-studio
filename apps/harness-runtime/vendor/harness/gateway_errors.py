"""Unity AI Gateway MCP 서비스 호출의 거절 처리 (docs/gateway-tools-mapping.md 4장 ④ — T192 실측).

| 거절 | Gateway 응답 | 하네스 |
|---|---|---|
| 호출 한도 | 429 · JSON-RPC -32005 | 잠시 뒤 다시(지수 대기, 최대 ``RETRIES`` 번) → 그래도 넘으면 "호출 한도" 로 답 |
| 정책 차단 | -32003 (사용량 403) | 차단 이유를 그대로 도구 결과로(모델이 답에 씀) + 스팬 속성 |
| 로그인 필요 | -32006 · 401 | 로그인 주소 ``/mcp-service-login?name=<서비스>`` 안내 |

그 밖의 오류는 그대로 올립니다(지금 동작 유지). 도구가 ``content_and_artifact`` 형식이면 (글, None) 으로 돌려줍니다.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from typing import Any

RETRIES = 3
RATE, BLOCKED, LOGIN = "rate_limited", "policy_blocked", "login_required"


def _leaves(e: BaseException) -> list[BaseException]:
    subs = getattr(e, "exceptions", None)  # ExceptionGroup (anyio task groups in the MCP client)
    if subs:
        return [x for s in subs for x in _leaves(s)]
    out = [e]
    if e.__cause__ is not None:
        out += _leaves(e.__cause__)
    return out


def classify(e: BaseException) -> tuple[str | None, str]:
    """Exception from an MCP tool call → (rate_limited | policy_blocked | login_required | None, message)."""
    for x in _leaves(e):
        err = getattr(x, "error", None)  # mcp.shared.exceptions.McpError → ErrorData(code, message)
        code = getattr(err, "code", None)
        msg = str(getattr(err, "message", None) or x)
        resp = getattr(x, "response", None)  # httpx.HTTPStatusError
        status = getattr(resp, "status_code", None)
        if code is None:
            m = re.search(r"(-320\d\d)", msg)
            code = int(m.group(1)) if m else None
        if code == -32005 or status == 429 or re.search(r"\b429\b|rate limit|Too Many Requests", msg, re.I):
            return RATE, msg
        if code == -32003 or status == 403 and "policy" in msg.lower():
            return BLOCKED, msg
        if code == -32006 or status == 401:
            return LOGIN, msg
    return None, str(e)


def guard_tool(tool, *, service: str, host: str, sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
               retries: int = RETRIES):
    """Wrap one Gateway MCP tool (in place) — retry on 429, explain policy blocks and login needs."""
    orig = tool.coroutine
    if orig is None:
        return tool
    pair = getattr(tool, "response_format", "content") == "content_and_artifact"

    def done(text: str):
        return (text, None) if pair else text

    async def run(*args, **kwargs):
        for i in range(retries):
            try:
                return await orig(*args, **kwargs)
            except Exception as e:  # noqa: BLE001 — classified below, unknown errors re-raised
                kind, msg = classify(e)
                if kind == RATE and i < retries - 1:
                    await sleep(min(2 ** i, 8))
                    continue
                if kind is None:
                    raise
                mark(kind, service, msg)
                if kind == RATE:
                    return done(f"[호출 한도] '{service}' 도구의 호출 한도에 걸렸습니다. 잠시 뒤 다시 물어 주세요. ({msg[:200]})")
                if kind == BLOCKED:
                    return done(f"[정책 차단] '{service}' 도구 호출이 정책으로 막혔습니다: {msg[:500]}")
                return done(f"[로그인 필요] '{service}' 도구는 먼저 로그인해야 합니다 — "
                            f"{host.rstrip('/')}/mcp-service-login?name={service} 에서 로그인한 뒤 다시 물어 주세요.")
        raise RuntimeError("unreachable")

    tool.coroutine = run
    return tool


def mark(kind: str, service: str, msg: str) -> None:
    """The refusal on the current span (tool span) — 트레이스에 이유 그대로."""
    try:
        import mlflow

        sp = mlflow.get_current_active_span()
        if sp is not None:
            sp.set_attributes({"gateway.refusal": kind, "gateway.service": service, "gateway.message": msg[:1000]})
    except Exception:  # noqa: BLE001 — tracing is best effort
        pass
