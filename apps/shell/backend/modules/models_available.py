"""/api/models/available — 과제가 고를 수 있는 모델 + 사람이 읽는 메타 (구성 탭 모델 카드 · 과제 › 모델 · 한도 · 관리 › 모델 서비스).

Source = Databricks: ``system.ai`` registered models (Unity Catalog) ∩ the platform policy tiers' allowed models.
The meta (등급 · 상대 비용 · 속도) is a display hint derived from the model family name, not a price list.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time

from fastapi import APIRouter, Depends

from backend import repo
from backend.deps import Ctx, ctx, project_roles
from backend.errors import forbidden, not_found
from backend.state import get_state

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/models", tags=["models"])
_CACHE: dict[str, tuple[float, list[str]]] = {}

PROVIDERS = [("claude", "Anthropic"), ("gpt", "OpenAI"), ("gemini", "Google"), ("llama", "Meta"), ("gemma", "Google"),
             ("qwen", "Alibaba"), ("mistral", "Mistral"), ("dbrx", "Databricks")]


def meta_of(name: str) -> dict:
    """Family-name hint → 등급 (빠른형 · 균형형 · 고성능형), relative cost 1~3, speed label."""
    leaf = name.split(".")[-1].lower()
    provider = next((p for k, p in PROVIDERS if k in leaf), "기타")
    if re.search(r"haiku|mini|flash|nano|small|8b|lite", leaf):
        tier, cost, speed = "빠른형", 1, "빠름"
    elif re.search(r"opus|pro|ultra|large|405b|o3|deep", leaf):
        tier, cost, speed = "고성능형", 3, "느림"
    else:
        tier, cost, speed = "균형형", 2, "보통"
    return {"provider": provider, "tier": tier, "relative_cost": cost, "speed": speed,
            "kind": "embedding" if re.search(r"embed|bge|gte", leaf) else "chat"}


def _system_ai_models() -> list[str]:
    hit = _CACHE.get("system.ai")
    if hit and time.monotonic() - hit[0] < 600:
        return hit[1]
    from databricks.sdk import WorkspaceClient

    names = [m.full_name for m in WorkspaceClient().registered_models.list(catalog_name="system", schema_name="ai")
             if m.full_name]
    _CACHE["system.ai"] = (time.monotonic(), names)
    return names


@router.get("/available", operation_id="models_available")
async def available(project: str | None = None, x: Ctx = Depends(ctx)):
    from sqlalchemy import select

    from platform_core.schema import policy_tiers

    st = get_state()
    async with st.engine.connect() as conn:
        if project:
            p = await repo.get_project(conn, project)
            if p is None:
                raise not_found("과제")
            if not (x.is_admin or project_roles(x, p)):
                raise forbidden()
        tiers = repo.rows((await conn.execute(select(policy_tiers))).all())
    allowed = {m: [t["id"] for t in tiers if m in (t.get("allowed_models") or [])]
               for t in tiers for m in (t.get("allowed_models") or [])}
    try:
        offered = set(await asyncio.to_thread(_system_ai_models))
    except Exception as e:  # noqa: BLE001 — listing refused → show the policy list unverified
        log.info("system.ai listing failed: %s", type(e).__name__)
        offered = None
    items = []
    for m, tier_ids in sorted(allowed.items()):
        items.append({"name": m, "label": m.split(".")[-1], "policy_tiers": tier_ids,
                      "offered": None if offered is None else is_offered(m, offered), **meta_of(m)})
    return {"items": items, "default": st.settings.default_model, "verified": offered is not None}


def is_offered(name: str, offered: set[str]) -> bool:
    """Policy names omit the ``databricks-`` prefix of the system.ai registered model (same model)."""
    cat, sch, leaf = (name.split(".") + ["", ""])[:3]
    return name in offered or f"{cat}.{sch}.databricks-{leaf}" in offered
