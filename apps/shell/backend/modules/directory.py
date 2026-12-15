"""/api/directory — 사람 · 그룹 찾기 (공용 UserPicker, UI v2).

Workspace SCIM read with the caller's token first (OBO). The shell's user scopes do not include an IAM scope, so a
forwarded token is normally refused → the app SP reads the same directory (read-only listing, the same fallback the
skills module uses for UC listing). Results: max 20, 60-second cache per (kind, query). Nothing is written.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from fastapi import APIRouter, Depends

from backend.deps import Ctx, ctx
from backend.errors import Problem

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/directory", tags=["directory"])
_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}
TTL_S = 60.0


def scim_filter(kind: str, q: str) -> str:
    v = q.replace('"', "").strip()
    if kind == "group":
        return f'displayName co "{v}"'
    return f'userName co "{v}" or displayName co "{v}"'


def to_item(kind: str, r: dict[str, Any]) -> dict[str, Any]:
    if kind == "group":
        return {"kind": "group", "id": r.get("id"), "name": r.get("displayName"), "email": None,
                "sub": f"그룹 · 구성원 {len(r.get('members') or [])}명" if r.get("members") is not None else "그룹"}
    emails = r.get("emails") or []
    email = next((e.get("value") for e in emails if e.get("primary")), None) or (emails[0].get("value") if emails else r.get("userName"))
    return {"kind": "user", "id": r.get("id"), "name": r.get("displayName") or r.get("userName"), "email": email or r.get("userName"),
            "sub": email or r.get("userName"), "active": r.get("active", True)}


def _list(client, kind: str, q: str) -> list[dict]:
    path = "/api/2.0/preview/scim/v2/Groups" if kind == "group" else "/api/2.0/preview/scim/v2/Users"
    attrs = "id,displayName" if kind == "group" else "id,userName,displayName,emails,active"
    r = client.api_client.do("GET", path, query={"filter": scim_filter(kind, q), "count": 20, "attributes": attrs})
    return [to_item(kind, x) for x in (r or {}).get("Resources") or []]


@router.get("/search", operation_id="directory_search")
async def search(q: str = "", kind: str = "user", x: Ctx = Depends(ctx)):
    from databricks.sdk import WorkspaceClient

    from backend.modules.skills import _host

    kind = "group" if kind == "group" else "user"
    q = (q or "").strip()
    if len(q) < 1:
        return {"items": [], "source": None}
    key = (kind, q.lower())
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < TTL_S:
        return {"items": hit[1], "source": "cache"}
    source = "user"
    try:
        if not x.caller.user_token:
            raise PermissionError("no user token")
        items = await asyncio.to_thread(_list, WorkspaceClient(host=_host(), token=x.caller.user_token, auth_type="pat"), kind, q)
    except Exception as e:  # noqa: BLE001 — scope refusal is expected (no IAM scope in user_api_scopes)
        log.info("directory search with user token failed (%s) — app SP read", type(e).__name__)
        source = "app"
        try:
            items = await asyncio.to_thread(_list, WorkspaceClient(), kind, q)
        except Exception as e2:  # noqa: BLE001
            raise Problem(502, "DIRECTORY_FAILED", "사용자 목록을 읽지 못했습니다", f"{type(e2).__name__}: {str(e2)[:200]}") from e2
    items = [i for i in items if i.get("active", True)][:20]
    _CACHE[key] = (time.monotonic(), items)
    return {"items": items, "source": source}
