"""HTTP 연결 도구 (Spec tool ``kind: http_connection``) — one UC HTTP connection, or a credential pool of them.

| piece           | Databricks                                                                              |
|-----------------|-----------------------------------------------------------------------------------------|
| call            | UC connection proxy ``POST /api/2.0/external-function`` (``serving_endpoints.http_request``) |
|                 | — credentials stay in UC, the caller needs USE CONNECTION, the remote status comes back  |
|                 | as a numeric ``error_code`` on failure                                                   |
| pool            | ``platform_core.pools.PoolStore`` on Lakebase ``connectors.*`` (same code as the shell API) |
|                 | — pick before the call, report after it; RLS limits an app SP to its project's pools      |
| audit           | ``connectors.pool_usage`` row per call (account · caller · result), ``core.audit_events`` |
|                 | row when an account is paused, MLflow span attributes on the agent's trace                |

Spec: ``{kind: http_connection, id, connection | pool_id, methods: [GET|POST], path_prefix}``.

Pool rules (설계 결정, the store enforces them): pool mode only after admin approval + terms confirmation (else the
first account only) · per-account per-minute / per-day limits · 429 · 403 · block · warning pauses that account at once
· same lookup within the pool's cache window is not asked again. This wrapper adds two rules of its own:

- a blocked call is **not** retried on another account — the source said stop, so the tool stops and says so
- no IP rotation · proxy · fingerprint · captcha handling of any kind (out of scope by decision)

Transport · pool backend · span are injected so the logic is unit-tested without the network.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import posixpath
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

log = logging.getLogger(__name__)

KIND = "http_connection"
METHODS = ("GET", "POST")
MAX_OUT = 20000
_CONN = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}$")


class HttpToolError(ValueError):
    """Bad spec or bad call arguments (shown to the model / the author as is)."""


# ═══════════════════════════════════════════════════════════════════════════════
# pure rules
# ═══════════════════════════════════════════════════════════════════════════════
def check_spec(t: dict) -> dict:
    """Spec tool dict → normalized dict. Exactly one of ``connection`` · ``pool_id``."""
    if t.get("kind", KIND) != KIND:
        raise HttpToolError(f"{t.get('id')}: kind 가 {KIND} 가 아닙니다")
    conn, pid = (t.get("connection") or "").strip(), (str(t.get("pool_id") or "")).strip()
    if bool(conn) == bool(pid):
        raise HttpToolError(f"{t.get('id')}: connection 또는 pool_id 중 하나만 적어 주세요")
    if conn and not _CONN.match(conn):
        raise HttpToolError(f"{t.get('id')}: UC 연결 이름이 올바르지 않습니다")
    if pid:
        try:
            pid = str(uuid.UUID(pid))
        except ValueError as e:
            raise HttpToolError(f"{t.get('id')}: pool_id 는 풀 ID(UUID)여야 합니다") from e
    methods = [m.upper() for m in (t.get("methods") or ["GET"])]
    if not methods or any(m not in METHODS for m in methods):
        raise HttpToolError(f"{t.get('id')}: methods 는 GET · POST 중에서 고릅니다")
    prefix = (t.get("path_prefix") or "").strip()
    if prefix:
        prefix = "/" + posixpath.normpath("/" + prefix).lstrip("/")
        prefix = "" if prefix == "/" else prefix
    return {"id": t["id"], "kind": KIND, "connection": conn or None, "pool_id": pid or None, "methods": methods,
            "path_prefix": prefix, "auth": t.get("auth", "user"), "description": t.get("description")}


def check_path(prefix: str, path: str) -> str:
    """Model-given path → path relative to the connection's base path. No scheme · host · ``..`` · outside prefix."""
    p = (path or "").strip()
    if "://" in p or p.startswith("//") or "\x00" in p or "?" in p or "#" in p:
        raise HttpToolError("경로만 적어 주세요 (주소 · 쿼리는 params 로)")
    if ".." in p.split("/"):
        raise HttpToolError("상위 경로(..)는 쓸 수 없습니다")
    full = posixpath.normpath("/" + p.lstrip("/")) if p else "/"
    if prefix and full != prefix and not full.startswith(prefix + "/"):
        raise HttpToolError(f"이 도구는 {prefix} 아래 경로만 부를 수 있습니다")
    return "" if full == "/" else full


def cache_key_of(method: str, path: str, params: dict | None, body: Any) -> str:
    raw = json.dumps([method.upper(), path, params or {}, body], sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def status_of(exc: BaseException) -> int | None:
    """Remote HTTP status carried by the UC proxy (numeric ``error_code``); platform errors → None."""
    code = str(getattr(exc, "error_code", "") or "")
    return int(code) if code.isdigit() and 100 <= int(code) <= 599 else None


def ok_status(status: int | None) -> bool:
    return status is not None and 200 <= status < 300


# ═══════════════════════════════════════════════════════════════════════════════
# transport — UC connection proxy
# ═══════════════════════════════════════════════════════════════════════════════
Transport = Callable[[str, str, str, "dict | None", Any], "tuple[int | None, bytes, str]"]
"""(connection, method, path, params, body) → (remote status | None, body bytes, error text)."""


def uc_transport(client) -> Transport:
    """``serving_endpoints.http_request`` with ``client``'s identity (user token on the shared runtime)."""
    from databricks.sdk.service.serving import ExternalFunctionRequestHttpMethod as M

    def _do(connection: str, method: str, path: str, params: dict | None, body: Any):
        try:
            r = client.serving_endpoints.http_request(
                connection, M(method), path or "/",
                params={k: str(v) for k, v in (params or {}).items()} or None,
                json=body if method == "POST" and body is not None else None)
        except Exception as e:  # noqa: BLE001 — remote status rides on error_code; platform errors keep their text
            return status_of(e), b"", f"{type(e).__name__}: {str(e).split('Config:')[0].strip()[:300]}"
        return getattr(r, "status_code", 200) or 200, r.content or b"", ""

    return _do


# ═══════════════════════════════════════════════════════════════════════════════
# pool backend — PoolStore on Lakebase
# ═══════════════════════════════════════════════════════════════════════════════
class PoolBackend(Protocol):
    def pool(self, pool_id: str) -> dict | None: ...

    def pick(self, pool_id: str, caller: str, cache_key: str | None) -> dict: ...

    def report(self, pool_id: str, use_id, status: int | None, warning: str | None, cache_key: str | None) -> dict: ...

    def audit_paused(self, pool: dict, result: dict, caller: str, status: int | None) -> None: ...


class StorePoolBackend:
    """``platform_core.pools.PoolStore`` over a sync SQLAlchemy engine (the runtime's own Lakebase identity).

    Cache bookkeeping: a ``pool_usage`` row keeps its ``cache_key`` only when the call succeeded (2xx) — so the
    store's cache lookup (``status = 'ok'`` + key) never answers from a failed call."""

    def __init__(self, engine) -> None:
        self.engine = engine

    def pool(self, pool_id: str) -> dict | None:
        from platform_core.pools import PoolStore

        with self.engine.begin() as c:
            return PoolStore(c).pool(uuid.UUID(pool_id))

    def pick(self, pool_id: str, caller: str, cache_key: str | None) -> dict:
        from datetime import datetime, timezone

        from platform_core.pools import PoolStore, remaining

        pid, now = uuid.UUID(pool_id), datetime.now(timezone.utc)
        with self.engine.begin() as c:
            s = PoolStore(c)
            r = s.pick(pid, caller, cache_key, now)
            if r.get("account") and not r.get("cache_hit"):
                acc = next((a for a in s.accounts(pid) if a["connection_name"] == r["account"]), {})
                used = s.usage(pid, now).get(r["account"], (0, 0))
                left_min, left_day = remaining(acc, *used)
                r["limits"] = {"per_minute": acc.get("per_minute"), "per_day": acc.get("per_day"),
                               "left_minute": left_min, "left_day": left_day}
        return r

    def report(self, pool_id: str, use_id, status: int | None, warning: str | None, cache_key: str | None) -> dict:
        from sqlalchemy import update

        from platform_core.pools import USAGE, PoolStore

        pid = uuid.UUID(pool_id)
        with self.engine.begin() as c:
            r = PoolStore(c).report(pid, use_id, status, warning)
            if r.get("found"):
                c.execute(update(USAGE).where(USAGE.c.id == use_id)
                          .values(cache_key=cache_key if ok_status(status) and not r.get("paused") else None))
        return r

    def audit_paused(self, pool: dict, result: dict, caller: str, status: int | None) -> None:
        """Same audit row as the shell's report API (작업함 → owner · admins). Best effort: the pause itself is
        already committed; a missing grant on ``core.audit_events`` must not hide the tool result."""
        try:
            from platform_core.schema import audit_events
            from platform_core.util import uuid7

            with self.engine.begin() as c:
                c.execute(audit_events.insert().values(
                    id=uuid7(), actor=caller, action="credential.pool.account_paused", target_type="credential_pool",
                    target_id=str(pool["id"]), project_id=pool.get("project_id"),
                    detail={"account": result.get("account"), "owner": result.get("owner"), "status_code": status,
                            "notify": ["owner", "admins"], "via": "harness"}))
        except Exception as e:  # noqa: BLE001
            log.warning("pool pause audit not written: %s", type(e).__name__)


def pool_backend_from_env(workspace_client=None) -> StorePoolBackend | None:
    """``AS_POOL_LAKEBASE_ENDPOINT`` (platform Lakebase endpoint path) → backend with the process identity
    (runtime / agent app SP). Unset → None (pool tools then answer "풀을 쓸 수 없습니다")."""
    import os

    ep = os.environ.get("AS_POOL_LAKEBASE_ENDPOINT")
    if not ep:
        return None
    from databricks.sdk import WorkspaceClient

    from platform_core.db import PgParams, TokenProvider, make_sync_engine, workspace_token_issuer

    w = workspace_client or WorkspaceClient()
    host = w.postgres.get_endpoint(name=ep).status.hosts.host
    user = os.environ.get("AS_POOL_LAKEBASE_USER") or getattr(w.config, "client_id", None) or w.current_user.me().user_name
    p = PgParams(host=host, user=user, database=os.environ.get("AS_POOL_LAKEBASE_DATABASE", "databricks_postgres"))
    return StorePoolBackend(make_sync_engine(p, TokenProvider(workspace_token_issuer(ep, w)), pool_size=2, max_overflow=2))


# ═══════════════════════════════════════════════════════════════════════════════
# result cache (values) — the store keeps the "asked already" record, this keeps the answer
# ═══════════════════════════════════════════════════════════════════════════════
class ResultCache:
    """Per-process TTL cache. A value is reused only when the store also confirms a successful lookup within the
    pool's cache window (``cache_hit``), so the audit shows every reuse."""

    def __init__(self, max_items: int = 2000, clock: Callable[[], float] = time.time) -> None:
        self._d: dict[str, tuple[float, str]] = {}
        self.max_items, self.clock = max_items, clock

    def get(self, key: str) -> str | None:
        v = self._d.get(key)
        if v is None or v[0] < self.clock():
            self._d.pop(key, None)
            return None
        return v[1]

    def put(self, key: str, value: str, ttl_s: float) -> None:
        if len(self._d) >= self.max_items:
            self._d.pop(next(iter(self._d)))
        self._d[key] = (self.clock() + ttl_s, value)


# ═══════════════════════════════════════════════════════════════════════════════
# the tool
# ═══════════════════════════════════════════════════════════════════════════════
def _mlflow_span(name: str):
    import mlflow
    from mlflow.entities import SpanType

    return mlflow.start_span(name=name, span_type=SpanType.TOOL)


@dataclass
class HttpConnectionTool:
    spec: dict
    transport: Transport
    caller: str
    pools: PoolBackend | None = None
    cache: ResultCache = field(default_factory=ResultCache)
    span: Callable[[str], Any] = _mlflow_span

    def __post_init__(self) -> None:
        self.spec = check_spec(self.spec)

    @property
    def name(self) -> str:
        return re.sub(r"[^a-zA-Z0-9_]", "_", "http_" + self.spec["id"])[:60]

    @property
    def description(self) -> str:
        s = self.spec
        base = s.get("description") or "등록된 외부 원천(UC 연결)에 HTTP 요청을 보내고 응답 본문을 받는다"
        return (f"{base}. method: {' · '.join(s['methods'])}, path: 연결 기준 상대 경로"
                + (f"({s['path_prefix']} 아래)" if s["path_prefix"] else "") + ", params: 쿼리 값, body: POST JSON")

    def call(self, path: str = "", params: dict | None = None, body: Any = None, method: str = "GET") -> str:
        s, method = self.spec, (method or "GET").upper()
        cm = self.span(f"http:{s['id']}")
        with (cm if cm is not None else contextlib.nullcontext()) as sp:
            attrs: dict[str, Any] = {"agent_studio.http.tool": s["id"], "agent_studio.http.method": method}
            try:
                if method not in s["methods"]:
                    raise HttpToolError(f"이 도구는 {' · '.join(s['methods'])} 만 씁니다")
                rel = check_path(s["path_prefix"], path)
                attrs["agent_studio.http.path"] = rel or "/"
                if sp is not None:
                    sp.set_inputs({"method": method, "path": rel or "/", "params": params or {}})
                out = self._pool_call(method, rel, params, body, attrs) if s["pool_id"] else \
                    self._direct(method, rel, params, body, attrs)
            except HttpToolError as e:
                attrs["agent_studio.http.result"] = "refused"
                out = str(e)
            if sp is not None:
                sp.set_attributes({k: v for k, v in attrs.items() if v is not None})
                sp.set_outputs({"chars": len(out), "result": attrs.get("agent_studio.http.result")})
            return out

    # ── paths ──
    def _direct(self, method, rel, params, body, attrs) -> str:
        conn = self.spec["connection"]
        attrs["agent_studio.http.connection"] = conn
        status, raw, err = self.transport(conn, method, rel, params, body)
        return self._answer(status, raw, err, attrs)

    def _pool_call(self, method, rel, params, body, attrs) -> str:
        pid = self.spec["pool_id"]
        attrs["agent_studio.pool.id"] = pid
        if self.pools is None:
            attrs["agent_studio.http.result"] = "no_pool_backend"
            return "자격 증명 풀을 이 실행 환경에서 쓸 수 없습니다 (풀 저장소 연결 없음). 관리자에게 알려 주세요."
        pool = self.pools.pool(pid)
        if pool is None:
            attrs["agent_studio.http.result"] = "no_pool"
            return "자격 증명 풀이 없거나 이 에이전트가 볼 수 없습니다."
        attrs["agent_studio.pool.mode"] = pool.get("mode")
        days = int(pool.get("cache_days") or 0)
        key = cache_key_of(method, rel, params, body) if days > 0 else None
        cached = self.cache.get(key) if key else None
        r = self.pools.pick(pid, self.caller, key if cached is not None else None)
        if r.get("cache_hit") and cached is not None:
            attrs |= {"agent_studio.pool.account": r.get("account"), "agent_studio.pool.cache_hit": True,
                      "agent_studio.http.result": "cache_hit"}
            return cached
        acc = r.get("account")
        if not acc:
            attrs |= {"agent_studio.pool.wait_s": r.get("wait_s"), "agent_studio.pool.reason": r.get("reason"),
                      "agent_studio.http.result": "limit"}
            when = "잠시 뒤(약 1분)" if r.get("wait_s") else "내일"
            return f"지금은 조회할 수 없습니다 — {r.get('reason')}. {when} 다시 시도해 주세요."
        lim = r.get("limits") or {}
        attrs |= {"agent_studio.pool.account": acc, "agent_studio.pool.cache_hit": False,
                  "agent_studio.pool.per_minute": lim.get("per_minute"), "agent_studio.pool.per_day": lim.get("per_day"),
                  "agent_studio.pool.left_minute": lim.get("left_minute"), "agent_studio.pool.left_day": lim.get("left_day")}
        status, raw, err = self.transport(acc, method, rel, params, body)
        warning = None  # only explicit source signals (status codes) — no content sniffing
        rep = self.pools.report(pid, r["use_id"], status, warning, key)
        if rep.get("paused"):
            attrs |= {"agent_studio.pool.paused": True, "agent_studio.http.status": status,
                      "agent_studio.http.result": "blocked"}
            self.pools.audit_paused(pool, rep, self.caller, status)
            return (f"원천이 이 계정의 요청을 막았습니다 (HTTP {status}). 계정을 중지하고 소유자 · 관리자에게 알렸습니다. "
                    "다른 계정으로 다시 시도하지 않습니다.")
        out = self._answer(status, raw, err, attrs)
        if key and ok_status(status):
            self.cache.put(key, out, days * 86400)
        return out

    @staticmethod
    def _answer(status, raw: bytes, err: str, attrs: dict) -> str:
        attrs["agent_studio.http.status"] = status
        if ok_status(status):
            attrs["agent_studio.http.result"] = "ok"
            return raw.decode("utf-8", "replace")[:MAX_OUT]
        attrs["agent_studio.http.result"] = "error"
        return f"원천 호출 실패 (HTTP {status if status is not None else '-'}): {err[:300]}"


# ═══════════════════════════════════════════════════════════════════════════════
# runner glue
# ═══════════════════════════════════════════════════════════════════════════════
def langchain_tools(tool_specs: list[dict], client, caller: str, pools: PoolBackend | None = None,
                    cache: ResultCache | None = None, transport: Transport | None = None) -> list:
    """Spec tools of kind ``http_connection`` → LangChain tools. ``client`` = the identity that holds USE CONNECTION
    (the user on the shared runtime, the agent app SP on its own app). ``caller`` = verified user email (audit)."""
    import asyncio

    from langchain_core.tools import StructuredTool

    tp = transport or uc_transport(client)
    shared = cache or ResultCache()
    out = []
    for t in tool_specs:
        if t.get("kind") != KIND:
            continue
        tool = HttpConnectionTool(t, tp, caller, pools, shared)

        async def _run(path: str = "", params: dict | None = None, body: dict | None = None, method: str = "GET",
                       _tool=tool) -> str:
            return await asyncio.to_thread(_tool.call, path, params, body, method)

        out.append(StructuredTool.from_function(coroutine=_run, name=tool.name, description=tool.description))
    return out
