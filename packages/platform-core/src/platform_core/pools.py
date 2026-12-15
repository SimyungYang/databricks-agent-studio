"""Credential pools — pick · report shared by the shell (API) and the runtime harness (HTTP tool wrapper).

One source (e.g. a public lookup API) with several of the project's own accounts (UC connections). Rules:
- pooling only after a platform admin approved it with a terms-of-service confirmation; otherwise the first account only
- each account stays within its own per-minute / per-day limits; when every account is at its limit the caller waits
- a 429 / 403 / block / warning from the source pauses that account at once (owner · admins are notified by the caller)
- every call is recorded (account · caller · result); same cache key within the window → no new lookup
- no IP / proxy / fingerprint / captcha features

Storage: Lakebase ``connectors.pools · pool_accounts · pool_usage`` (migration connectors_0002). ``PoolStore`` works
on a sync SQLAlchemy connection so the runtime (its own SP, sync code) and the shell (``run_sync``) share it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import (Boolean, Column, DateTime, Integer, MetaData, Table, Text, and_, desc, func, select, update)
from sqlalchemy.dialects.postgresql import UUID

_md = MetaData()
POOLS = Table(
    "pools", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("name", Text), Column("source", Text),
    Column("project_id", UUID(as_uuid=True)), Column("mode", Text), Column("strategy", Text), Column("cache_days", Integer),
    Column("status", Text), Column("tos_url", Text), Column("tos_confirmed", Boolean), Column("approved_by", Text),
    Column("approved_at", DateTime(timezone=True)), Column("created_by", Text), Column("created_at", DateTime(timezone=True)),
    schema="connectors")
ACCOUNTS = Table(
    "pool_accounts", _md,
    Column("pool_id", UUID(as_uuid=True), primary_key=True), Column("connection_name", Text, primary_key=True),
    Column("owner", Text), Column("per_minute", Integer), Column("per_day", Integer), Column("position", Integer),
    Column("paused", Boolean), Column("paused_reason", Text), Column("paused_at", DateTime(timezone=True)), schema="connectors")
USAGE = Table(
    "pool_usage", _md,
    Column("id", UUID(as_uuid=True), primary_key=True), Column("pool_id", UUID(as_uuid=True)), Column("connection_name", Text),
    Column("caller", Text), Column("cache_key", Text), Column("status", Text), Column("at", DateTime(timezone=True)),
    schema="connectors")

BLOCK_CODES = {"429", "403", "418", "451"}


# ── pure rules (unit tested) ──────────────────────────────────────────────────────
def remaining(acc: dict, used_min: int, used_day: int) -> tuple[int | None, int | None]:
    return ((acc["per_minute"] - used_min) if acc.get("per_minute") else None,
            (acc["per_day"] - used_day) if acc.get("per_day") else None)


def pick_account(accounts: list[dict], usage: dict[str, tuple[int, int]], *, mode: str, strategy: str,
                 last: str | None = None) -> dict:
    """``usage[name] = (calls in the last minute, calls today)`` → ``{"account": name}`` or ``{"wait_s", "reason"}``."""
    active = [a for a in sorted(accounts, key=lambda a: a.get("position", 0)) if not a.get("paused")]
    if mode != "pool":
        active = active[:1]
    if not active:
        return {"wait_s": None, "reason": "쓸 수 있는 계정이 없습니다 (모두 중지)"}

    def left(a):
        return remaining(a, *usage.get(a["connection_name"], (0, 0)))

    ok = [a for a in active if all(v is None or v > 0 for v in left(a))]
    if not ok:
        day_full = all(left(a)[1] is not None and left(a)[1] <= 0 for a in active)
        return {"wait_s": None if day_full else 60,
                "reason": "오늘 한도를 모두 썼습니다" if day_full else "분당 한도에 닿아 잠시 기다립니다"}
    if strategy == "most_remaining":
        def score(a):
            m, d = left(a)
            return (-(d if d is not None else 10**9), -(m if m is not None else 10**9), a.get("position", 0))
        return {"account": sorted(ok, key=score)[0]["connection_name"]}
    names = [a["connection_name"] for a in active]
    start = (names.index(last) + 1) if last in names else 0
    free = {a["connection_name"] for a in ok}
    for i in range(len(names)):
        if names[(start + i) % len(names)] in free:
            return {"account": names[(start + i) % len(names)]}
    return {"account": ok[0]["connection_name"]}  # pragma: no cover


def should_pause(status_code: int | str | None, warning: str | None = None) -> bool:
    return str(status_code) in BLOCK_CODES or bool(warning and warning.strip())


# ── store (sync connection; the shell calls it through AsyncConnection.run_sync) ─────
class PoolStore:
    def __init__(self, conn):
        self.c = conn

    def pool(self, pid) -> dict | None:
        r = self.c.execute(select(POOLS).where(POOLS.c.id == pid)).first()
        return dict(r._mapping) if r else None

    def accounts(self, pid) -> list[dict]:
        return [dict(r._mapping) for r in self.c.execute(select(ACCOUNTS).where(ACCOUNTS.c.pool_id == pid)).all()]

    def usage(self, pid, now: datetime) -> dict[str, tuple[int, int]]:
        day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        rows = self.c.execute(select(USAGE.c.connection_name,
                                     func.count().filter(USAGE.c.at >= now - timedelta(minutes=1)), func.count())
                              .where(and_(USAGE.c.pool_id == pid, USAGE.c.at >= day0, USAGE.c.status != "cache_hit"))
                              .group_by(USAGE.c.connection_name)).all()
        return {r[0]: (int(r[1]), int(r[2])) for r in rows}

    def pick(self, pid, caller: str, cache_key: str | None = None, now: datetime | None = None) -> dict:
        """Choose + record (one transaction — caller commits)."""
        now = now or datetime.now(timezone.utc)
        p = self.pool(pid)
        if p is None:
            return {"wait_s": None, "reason": "풀이 없습니다"}
        if cache_key and p.get("cache_days"):
            hit = self.c.execute(select(USAGE.c.connection_name).where(and_(
                USAGE.c.pool_id == pid, USAGE.c.cache_key == cache_key, USAGE.c.status == "ok",
                USAGE.c.at >= now - timedelta(days=p["cache_days"]))).limit(1)).first()
            if hit:
                self.c.execute(USAGE.insert().values(id=uuid.uuid4(), pool_id=pid, connection_name=hit[0], caller=caller,
                                                     cache_key=cache_key, status="cache_hit", at=now))
                return {"cache_hit": True, "account": hit[0], "mode": p["mode"]}
        last = self.c.execute(select(USAGE.c.connection_name).where(and_(USAGE.c.pool_id == pid, USAGE.c.status != "cache_hit"))
                              .order_by(desc(USAGE.c.at)).limit(1)).scalar()
        r = pick_account(self.accounts(pid), self.usage(pid, now), mode=p["mode"], strategy=p["strategy"], last=last)
        if r.get("account"):
            uid = uuid.uuid4()
            self.c.execute(USAGE.insert().values(id=uid, pool_id=pid, connection_name=r["account"], caller=caller,
                                                 cache_key=cache_key, status="picked", at=now))
            r["use_id"] = uid
        return r | {"mode": p["mode"]}

    def report(self, pid, use_id, status_code: int | None, warning: str | None = None) -> dict[str, Any]:
        u = self.c.execute(select(USAGE).where(and_(USAGE.c.id == use_id, USAGE.c.pool_id == pid))).first()
        if u is None:
            return {"found": False, "paused": False}
        u = dict(u._mapping)
        pause = should_pause(status_code, warning)
        self.c.execute(update(USAGE).where(USAGE.c.id == use_id).values(status="blocked" if pause else "ok"))
        owner = None
        if pause:
            self.c.execute(update(ACCOUNTS).where(and_(ACCOUNTS.c.pool_id == pid, ACCOUNTS.c.connection_name == u["connection_name"]))
                           .values(paused=True, paused_reason=f"원천 응답 {status_code or ''} {warning or ''}".strip(),
                                   paused_at=datetime.now(timezone.utc)))
            owner = self.c.execute(select(ACCOUNTS.c.owner).where(and_(ACCOUNTS.c.pool_id == pid,
                                                                       ACCOUNTS.c.connection_name == u["connection_name"]))).scalar()
        return {"found": True, "paused": pause, "account": u["connection_name"], "owner": owner}


# ── row security mapping (migration connectors_0004 RLS) ─────────────────────────────
PRINCIPALS = Table(
    "pool_principals", _md,
    Column("principal", Text, primary_key=True), Column("project_id", UUID(as_uuid=True), primary_key=True),
    Column("added_by", Text), Column("added_at", DateTime(timezone=True)), schema="connectors")


def map_principal(conn, principal: str, project_id, added_by: str) -> None:
    """Let an agent app SP's Postgres role see its project's pools (the publish flow calls this when it grants the
    app its minimal table rights). Idempotent. Must run as the table owner (the shell)."""
    from sqlalchemy.dialects.postgresql import insert

    conn.execute(insert(PRINCIPALS).values(principal=principal, project_id=project_id, added_by=added_by,
                                           added_at=datetime.now(timezone.utc)).on_conflict_do_nothing())


def unmap_principal(conn, principal: str, project_id) -> None:
    conn.execute(PRINCIPALS.delete().where(and_(PRINCIPALS.c.principal == principal, PRINCIPALS.c.project_id == project_id)))


def pool_connections(conn, pool_ids: list) -> dict[str, list[str]]:
    """pool id → member UC connection names (for the publish Job's USE CONNECTION grants). Runs as the shell."""
    out: dict[str, list[str]] = {str(p): [] for p in pool_ids}
    if not pool_ids:
        return out
    for r in conn.execute(select(ACCOUNTS.c.pool_id, ACCOUNTS.c.connection_name).where(ACCOUNTS.c.pool_id.in_(pool_ids))
                          .order_by(ACCOUNTS.c.position)).all():
        out.setdefault(str(r[0]), []).append(r[1])
    return out
