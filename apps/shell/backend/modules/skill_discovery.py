"""스킬 추천 · 자동 찾기 (C 혼합, ui-plan-v2 5.10 · 6.3).

- ``POST /api/skills/recommend``: instruction → 3~5 skills. Candidates = the caller's skill library (UC ⨝ studio
  state, same as the picker) ranked lexically (``harness.skill_search``, top 30) → re-ranked by the project model
  with a one-line reason. Model failure → lexical order with a plain reason (never an empty answer).
- ``discovery_param``: the compact candidate list the publish / preview Job bakes into the placement plan for the
  runtime ``find_skills`` tool (scope · certified · risk ceiling applied here AND again in the compiler).
- ``GET /api/quality/agents/{id}/skill-loads``: how often the agent auto-loaded skills (trace tag
  ``agent_studio.auto_skills`` written by the harness) — 품질 1단계 · 운영 현황.
"""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend import repo
from backend.deps import Ctx, ctx
from backend.errors import Problem, not_found
from backend.state import get_state
from harness.skill_search import allowed, rank

router = APIRouter(tags=["skill-discovery"])


async def usage_counts() -> Counter:
    """How many agents (drafts) pin each skill ref — the "쓰는 에이전트" signal."""
    c: Counter = Counter()
    async with get_state().engine.connect() as conn:
        for a in await repo.list_agents(conn):
            for sk in ((a.get("draft_spec") or {}).get("spec") or {}).get("skills") or []:
                if sk.get("ref"):
                    c[sk["ref"]] += 1
    return c


def _quality(i: dict) -> float | None:
    ts = i.get("test_summary") or {}
    v = ts.get("accuracy") if isinstance(ts, dict) else None
    return round(float(v) * 100) if isinstance(v, (int, float)) else None


async def library_for(x: Ctx, project_key: str | None) -> list[dict]:
    from backend.modules.skills import build_library

    items = [i for i in await build_library(x, project_key) if i.get("in_uc")]
    used = await usage_counts()
    for i in items:
        i["used_by"] = used.get(i["ref"], 0)
        i["quality"] = _quality(i)
    return items


RERANK_SYSTEM = """당신은 사내 에이전트에 붙일 스킬(업무 요령 묶음)을 고르는 도우미입니다.
에이전트 지시문과 후보 스킬 목록을 받으면 꼭 맞는 것만 3~5개 골라 JSON 배열 한 개만 출력합니다(설명 없이).
[{"ref": "후보의 ref", "reason": "왜 맞는지 한 문장(한국어, 40자 이내)"}]
후보에 없는 ref 는 쓰지 않습니다. 맞는 것이 적으면 적게 고릅니다."""


class RecommendIn(BaseModel):
    instruction: str = Field(min_length=2, max_length=8000)
    project_key: str | None = None
    picked: list[str] = []
    k: int = Field(default=5, ge=1, le=8)
    rerank: bool = True


@router.post("/api/skills/recommend", operation_id="skills_recommend")
async def recommend(body: RecommendIn, x: Ctx = Depends(ctx)):
    items = await library_for(x, body.project_key)
    pool = [i for i in items if i["status"] in ("certified", "published") and i["ref"] not in set(body.picked)]
    top = rank(body.instruction, pool, k=30)
    if not top:  # nothing lexical — fall back to the most used certified skills
        top = [(i, 0.0) for i in sorted(pool, key=lambda i: -i["used_by"])[:body.k]]
    chosen: list[tuple[dict, str]] = []
    model_used = False
    if body.rerank and body.project_key and x.caller.user_token and len(top) > 1:
        from backend.modules.studio import _model_call, parse_json_block  # noqa: F401 (shared helpers)

        async with get_state().engine.connect() as conn:
            p = await repo.get_project(conn, body.project_key)
        if p is not None:
            menu = [{"ref": c["ref"], "name": c["name"], "description": (c.get("description") or "")[:200]} for c, _ in top]
            msgs = [{"role": "system", "content": RERANK_SYSTEM},
                    {"role": "user", "content": json.dumps({"instruction": body.instruction[:3000], "candidates": menu}, ensure_ascii=False)}]
            try:
                out = await _model_call(x, p, msgs, max_tokens=800)
                arr = json.loads(out[out.index("["): out.rindex("]") + 1])
                by_ref = {c["ref"]: c for c, _ in top}
                for r in arr:
                    if isinstance(r, dict) and r.get("ref") in by_ref and all(r["ref"] != c["ref"] for c, _ in chosen):
                        chosen.append((by_ref[r["ref"]], str(r.get("reason") or "")[:80]))
                model_used = bool(chosen)
            except Exception:  # noqa: BLE001 — model down / unparsable → lexical order below
                chosen = []
    if not chosen:
        chosen = [(c, "지시문의 할 일과 설명이 비슷합니다") for c, _ in top[: body.k]]
    return {"items": [{"skill_id": c.get("id"), "ref": c["ref"], "name": c["name"], "description": c.get("description", ""),
                       "risk": c.get("risk", "read"), "scope": c.get("scope"), "reason": reason,
                       "signals": {"certified": bool(c.get("certified")), "used_by": c.get("used_by", 0),
                                   "score": c.get("quality")}}
                      for c, reason in chosen[: body.k]],
            "ranker": "model" if model_used else "lexical", "candidates": len(top)}


async def discovery_param(x: Ctx, project: dict, spec: dict) -> str:
    """Compact ``[[ref, risk, scope, used_by], …]`` for the Job, or '' when auto discovery is off."""
    s = (spec or {}).get("spec") or {}
    cfg = s.get("skills_auto_discover") or {}
    if not cfg.get("enabled"):
        return ""
    pinned = [sk.get("ref") for sk in s.get("skills") or []]
    items = await library_for(x, project["key"])
    keep = [i for i in items if (i.get("scope") == "standard" or i.get("project_key") == project["key"])
            and allowed(i, scope=cfg.get("scope") or ("project", "standard"), certified_only=cfg.get("certified_only", True),
                        risk_max=cfg.get("risk_max") or "read", exclude=pinned)]
    keep.sort(key=lambda i: -i.get("used_by", 0))
    return json.dumps([[i["ref"], i.get("risk") or "read", i.get("scope") or "project", i.get("used_by", 0)] for i in keep[:150]],
                      ensure_ascii=False, separators=(",", ":"))


def count_auto_loads(tag_values: list[str | None]) -> dict[str, Any]:
    c: Counter = Counter()
    with_auto = 0
    for v in tag_values:
        refs = [r for r in (v or "").split(",") if r]
        with_auto += bool(refs)
        c.update(refs)
    n = len(tag_values)
    return {"traces": n, "with_auto": with_auto, "ratio": round(with_auto / n, 3) if n else 0.0,
            "skills": [{"ref": r, "name": r.split(".")[-1], "count": k, "suggest_pin": k >= 3} for r, k in c.most_common(20)]}


@router.get("/api/quality/agents/{agent_id}/skill-loads", operation_id="quality_skill_loads")
async def skill_loads(agent_id: str, days: int = 7, preview: bool = False, x: Ctx = Depends(ctx)):
    """Auto-loaded skills of the recent traces (published experiment, or the preview experiment)."""
    import time

    from backend.modules.studio import PREVIEW_KIND, _agent_for_builder

    st = get_state()
    async with st.engine.connect() as conn:
        a, _ = await _agent_for_builder(conn, x, agent_id)
        exp = a.get("experiment_id")
        if preview:
            j = await repo.latest_job_for(conn, PREVIEW_KIND, a["id"])
            exp = ((j or {}).get("result") or {}).get("experiment_id")
    if not exp or exp == "pending":
        return count_auto_loads([]) | {"experiment": None}
    since = int((time.time() - max(1, min(days, 30)) * 86400) * 1000)

    def _search() -> list[str | None]:
        import mlflow

        mlflow.set_tracking_uri("databricks")
        ts = mlflow.search_traces(locations=[exp], filter_string=f"trace.timestamp_ms >= {since}", max_results=300,
                                  return_type="list")
        return [(t.info.tags or {}).get("agent_studio.auto_skills") for t in ts]

    try:
        vals = await asyncio.to_thread(_search)
    except Exception as e:  # noqa: BLE001
        raise Problem(502, "TRACE_READ_FAILED", "실행 기록을 읽지 못했습니다", f"{type(e).__name__}: {str(e)[:200]}") from e
    return count_auto_loads(vals) | {"experiment": exp, "days": days}


async def _unused(agent_id: str) -> None:  # pragma: no cover — keeps not_found imported for future use
    raise not_found(agent_id)
