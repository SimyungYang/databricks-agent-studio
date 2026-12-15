"""Lakebase connection with OAuth token rotation (plan 7.2 · POC-25).

- The Postgres password is a 1-hour OAuth token from ``w.postgres.generate_database_credential``.
- ``TokenProvider.refresher()`` renews it every ``refresh_s`` (default 30 min) in the background.
- Every *new* physical connection gets the freshest token via the ``do_connect`` event; open
  connections are unaffected by expiry. ``pool_recycle`` (45 min) keeps connections younger than the token.
- No module-level clients: everything is built explicitly at app start (import-order safe, testable).
"""

from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

log = logging.getLogger(__name__)


class TokenProvider:
    def __init__(self, issue: Callable[[], str], refresh_s: int = 1800) -> None:
        self._issue = issue
        self.refresh_s = refresh_s
        self._token: str | None = None
        self._issued_at = 0.0
        self.issue_count = 0
        self._lock = threading.Lock()

    def refresh(self) -> str:
        tok = self._issue()
        with self._lock:
            self._token = tok
            self._issued_at = time.monotonic()
            self.issue_count += 1
        return tok

    def current(self) -> str:
        """Cached token; issues one if empty or older than refresh_s (covers a stalled refresher)."""
        with self._lock:
            tok, age = self._token, time.monotonic() - self._issued_at
        if tok is None or age >= self.refresh_s:
            return self.refresh()
        return tok

    async def refresher(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self.refresh)
            except Exception:  # keep the loop alive; current() falls back to on-demand issue
                log.exception("lakebase token refresh failed")
            await asyncio.sleep(self.refresh_s)


def workspace_token_issuer(endpoint: str, workspace_client=None) -> Callable[[], str]:
    def _issue() -> str:
        from databricks.sdk import WorkspaceClient

        w = workspace_client or WorkspaceClient()
        return w.postgres.generate_database_credential(endpoint=endpoint).token

    return _issue


@dataclass(frozen=True)
class PgParams:
    host: str
    user: str
    database: str
    port: str = "5432"
    sslmode: str = "require"

    @classmethod
    def from_env(cls) -> PgParams:
        return cls(host=os.environ["PGHOST"], user=os.environ["PGUSER"],
                   database=os.environ.get("PGDATABASE", "databricks_postgres"),
                   port=os.environ.get("PGPORT", "5432"), sslmode=os.environ.get("PGSSLMODE", "require"))

    def url(self, async_: bool = True) -> str:
        from urllib.parse import quote

        # psycopg 3 serves both sync and async SQLAlchemy dialects
        return f"postgresql+psycopg://{quote(self.user, safe='')}@{self.host}:{self.port}/{self.database}"


def inject_token(tokens: TokenProvider):
    def _on_connect(dialect, conn_rec, cargs, cparams):
        cparams["password"] = tokens.current()

    return _on_connect


def make_async_engine(params: PgParams, tokens: TokenProvider, **kw) -> AsyncEngine:
    opts = dict(pool_size=5, max_overflow=10, pool_pre_ping=True, pool_recycle=45 * 60,
                connect_args={"sslmode": params.sslmode})
    opts.update(kw)
    opts = {k: v for k, v in opts.items() if v is not None}
    engine = create_async_engine(params.url(), **opts)
    event.listen(engine.sync_engine, "do_connect", inject_token(tokens))
    return engine


def make_sync_engine(params: PgParams, tokens: TokenProvider, **kw) -> Engine:
    opts = dict(pool_pre_ping=True, pool_recycle=45 * 60, connect_args={"sslmode": params.sslmode})
    opts.update(kw)
    engine = create_engine(params.url(), **opts)
    event.listen(engine, "do_connect", inject_token(tokens))
    return engine


def session_factory(engine: AsyncEngine) -> async_sessionmaker:
    return async_sessionmaker(engine, expire_on_commit=False)
