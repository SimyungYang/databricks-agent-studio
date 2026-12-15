"""Caller identity for app requests (plan 7.1).

Databricks Apps ingress adds ``X-Forwarded-Email`` and (with user_api_scopes) ``X-Forwarded-Access-Token``.
The user token is request-scoped and short-lived: never store it, never log it.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from fastapi import Header, HTTPException


@dataclass(frozen=True)
class Caller:
    email: str
    user_token: str | None = field(default=None, repr=False)

    @property
    def has_token(self) -> bool:
        return bool(self.user_token)


def caller(x_forwarded_email: str | None = Header(None),
           x_forwarded_access_token: str | None = Header(None)) -> Caller:
    if not x_forwarded_email:
        raise HTTPException(401, detail="로그인 정보가 없습니다")
    return Caller(x_forwarded_email, x_forwarded_access_token)


def user_client_from(c: Caller):
    """Per-request OBO client. ``auth_type="pat"`` keeps the app SP env vars from colliding."""
    from databricks.sdk import WorkspaceClient

    if not c.user_token:
        raise HTTPException(403, detail="사용자 권한 대행 범위가 없습니다")
    host = os.environ.get("DATABRICKS_HOST", "")
    if host and not host.startswith("http"):
        host = "https://" + host
    return WorkspaceClient(host=host, token=c.user_token, auth_type="pat")


class GroupCache:
    """Per-instance TTL cache of a caller's group names (plan: 5 minutes). Source of truth = real groups."""

    def __init__(self, ttl_s: int = 300) -> None:
        self.ttl_s = ttl_s
        self._d: dict[str, tuple[float, frozenset[str]]] = {}

    def get(self, email: str) -> frozenset[str] | None:
        hit = self._d.get(email)
        if hit and time.monotonic() - hit[0] < self.ttl_s:
            return hit[1]
        return None

    def put(self, email: str, groups: set[str] | frozenset[str]) -> frozenset[str]:
        fs = frozenset(groups)
        self._d[email] = (time.monotonic(), fs)
        return fs

    def invalidate(self, email: str) -> None:
        self._d.pop(email, None)
