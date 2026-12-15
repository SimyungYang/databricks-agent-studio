"""memory_purge — delete agent memory (Agent Memory · Sessions API) for one person or by retention policy.

Modes
  user       — "내 기억 지우기": every session (or the listed session ids) of ``actor`` in the session stores AND
               every memory entry of ``actor`` in the memory stores. Sessions and memories are separate
               resources — deleting a session leaves its memories, so both are removed.
  retention  — per store: sessions whose last activity is older than ``days``; memory entries older than
               ``days`` for every actor seen in the paired session store (no bulk/TTL API exists).
``dry_run`` only counts. Idempotent (already-deleted items are skipped). Last line ``AGENT_STUDIO_RESULT=<json>``.
Parameters: --root --config_b64 (base64 JSON) --deletion_id
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import re
import sys
import zlib
from datetime import datetime, timedelta, timezone
from typing import Any

log = logging.getLogger("memory_purge")
STORE_RE = re.compile(r"^(memory|session)-stores/[a-z][a-z0-9-]{1,55}$")


def decode_config(b64: str) -> dict:
    raw = base64.b64decode(b64)
    try:
        raw = zlib.decompress(raw)
    except zlib.error:
        pass
    return json.loads(raw.decode("utf-8"))


def validate(cfg: dict) -> dict:
    mode = cfg.get("mode")
    if mode not in ("user", "retention"):
        raise ValueError("mode must be user or retention")
    if mode == "user" and not str(cfg.get("actor") or "").strip():
        raise ValueError("actor is required for mode=user (never purge without a verified identity)")
    for s in [*cfg.get("session_stores", []), *cfg.get("memory_stores", []),
              *[r.get("session_store") or "" for r in cfg.get("retention", []) if r.get("session_store")],
              *[r.get("memory_store") or "" for r in cfg.get("retention", []) if r.get("memory_store")]]:
        if not STORE_RE.match(s):
            raise ValueError(f"invalid store name {s!r}")
    return cfg


def ts(v) -> datetime | None:
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    s = str(v).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def actor_filter(actor: str) -> str:
    return 'actor_id = "' + actor.replace("\\", "\\\\").replace('"', '\\"') + '"'


def purge_user(api, cfg: dict) -> dict[str, Any]:
    actor, dry = cfg["actor"], bool(cfg.get("dry_run"))
    only = set(cfg.get("session_ids") or [])
    out = {"sessions": 0, "memories": 0, "stores": []}
    for store in cfg.get("session_stores", []):
        n = 0
        for s in list(api.list_sessions(store, filter=actor_filter(actor), page_size=100)):
            if s.actor_id != actor or (only and s.session_id not in only):
                continue
            n += 1
            if not dry:
                _delete(api.delete_session, s.name)
        out["sessions"] += n
        out["stores"].append({"store": store, "deleted": n})
    if not only:  # a full "delete my memory" also clears long-term memory entries
        for store in cfg.get("memory_stores", []):
            n = 0
            for m in list(api.list_memories(store, actor, page_size=100)):
                if m.actor_id != actor:
                    continue
                n += 1
                if not dry:
                    _delete(api.delete_memory, m.name)
            out["memories"] += n
            out["stores"].append({"store": store, "deleted": n})
    return out


def purge_retention(api, cfg: dict, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    dry = bool(cfg.get("dry_run"))
    out = {"sessions": 0, "memories": 0, "stores": []}
    for rule in cfg.get("retention", []):
        cutoff = now - timedelta(days=int(rule["days"]))
        actors: set[str] = set()
        if rule.get("session_store"):
            n = 0
            for s in list(api.list_sessions(rule["session_store"], order_by="create_time", page_size=100)):
                actors.add(s.actor_id)
                last = ts(s.last_activity_time) or ts(s.update_time) or ts(s.create_time)
                if last and last < cutoff:
                    n += 1
                    if not dry:
                        _delete(api.delete_session, s.name)
            out["sessions"] += n
            out["stores"].append({"store": rule["session_store"], "deleted": n, "cutoff": cutoff.isoformat()})
        if rule.get("memory_store"):
            n = 0
            for a in sorted(actors | set(rule.get("actors") or [])):
                for m in list(api.list_memories(rule["memory_store"], a, page_size=100)):
                    t = ts(m.update_time) or ts(m.create_time)
                    if t and t < cutoff:
                        n += 1
                        if not dry:
                            _delete(api.delete_memory, m.name)
            out["memories"] += n
            out["stores"].append({"store": rule["memory_store"], "deleted": n, "actors": len(actors)})
    return out


def _delete(fn, name: str) -> None:
    try:
        fn(name)
    except Exception as e:  # noqa: BLE001 — already gone is success (idempotent re-run)
        if "not found" not in str(e).lower() and "does not exist" not in str(e).lower():
            raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="")
    ap.add_argument("--config_b64", required=True)
    ap.add_argument("--deletion_id", default="")
    a, _ = ap.parse_known_args(argv)
    if a.root:
        sys.path.insert(0, f"{a.root.rstrip('/')}/packages/platform-core/src")
    logging.basicConfig(level=logging.INFO)
    from databricks.sdk import WorkspaceClient

    try:
        from platform_core.jobs import emit_result
    except ImportError:
        def emit_result(r):
            print("AGENT_STUDIO_RESULT=" + json.dumps(r, ensure_ascii=False, default=str, separators=(",", ":")),
                  flush=True)
    try:
        cfg = validate(decode_config(a.config_b64))
        api = WorkspaceClient().agent_kit
        out = purge_user(api, cfg) if cfg["mode"] == "user" else purge_retention(api, cfg)
        emit_result({"ok": True, "deletion_id": a.deletion_id, "mode": cfg["mode"],
                     "dry_run": bool(cfg.get("dry_run")), **out})
        return 0
    except Exception as e:  # noqa: BLE001
        log.exception("memory purge failed")
        emit_result({"ok": False, "deletion_id": a.deletion_id, "error": str(e)[:2000]})
        raise


if __name__ == "__main__":
    main()  # no sys.exit: serverless marks SystemExit(0) as a failed run
