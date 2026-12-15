"""Placement plan = compiled Agent Spec for the shared harness runtime (plan 7.4 "배치 계획 JSON").

Source of truth: Lakebase ``builder.agent_versions`` / ``builder.placements`` (written by the shell).
The JSON on the UC Volume (``<catalog>.agent_platform.placements/<runtime_id>/<agent_id>.json``) is the
*published copy* the runtime reads — written by the publish job only after the Lakebase row exists.
This module is dependency-light (pydantic + agent_spec) so jobs can import it without LangChain.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from agent_spec import AgentSpec

from agent_spec.profiles import PROFILES as HARNESS_PROFILES  # noqa: E402  (single source)
from agent_spec.profiles import resolve as _resolve_profile  # noqa: E402


class PlanSkill(BaseModel):
    name: str
    ref: str
    catalog: str
    schema_: str
    description: str = ""
    loading: str = "progressive"


class PlanPrompt(BaseModel):
    uri: str | None = None  # prompts:/c.s.name@production
    name: str | None = None
    version: int | None = None
    text_snapshot: str  # resolved text at publish time (fallback if the registry is unreachable)


class PlacementPlan(BaseModel):
    plan_version: int = 1
    runtime_id: str
    agent_id: str
    agent_name: str
    display_name: str
    project_key: str
    agent_version_id: str
    semver: str
    spec_hash: str
    allowed_groups: list[str]
    experiment_id: str
    model: dict[str, Any]
    prompt: PlanPrompt
    skills: list[PlanSkill] = []
    tools: list[dict[str, Any]] = []
    knowledge: list[dict[str, Any]] = []  # document blocks (search index UC name + retrieval options)
    memory: dict[str, Any] = {}  # long-term memory store resolved by the shell at publish (memory rules)
    # skills.auto_discover (C 혼합): {enabled, scope, certified_only, risk_max, max_loads, candidates:[{name, ref,
    # catalog, schema_, description, risk, scope, certified}]} — candidates are the shell's filtered library snapshot
    skill_discovery: dict[str, Any] = {}
    harness: dict[str, Any]
    channels: list[str] = ["hub-chat"]
    scope: dict[str, list[str]] = {}
    authoring_mode: str = "nocode"
    # 흐름 (T190D2): a published multi-agent flow other than 감독형 (감독형 = members folded into ``tools``) — the
    # runtime runs it with ``harness.flow_runtime`` instead of the single ReAct loop. ``members`` = the published
    # plans of the hub agents the flow calls, pinned by the publish Job (an agent app only has its own plan).
    workflow: dict[str, Any] = {}
    members: dict[str, dict[str, Any]] = {}
    active: bool = True
    published_at: str = ""

    @property
    def ref(self) -> str:
        return f"{self.agent_id}@{self.semver}"

    def etag(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()[:16]


def resolve_harness(profile: str, overrides: dict[str, Any]) -> dict[str, Any]:
    return _resolve_profile(profile, overrides)


def compile_shared(spec: AgentSpec, *, runtime_id: str, agent_id: str, agent_version_id: str,
                   experiment_id: str, allowed_groups: list[str], prompt: PlanPrompt,
                   skill_descriptions: dict[str, str] | None = None,
                   discovery_candidates: list[dict[str, Any]] | None = None) -> PlacementPlan:
    s, m = spec.spec, spec.metadata
    if s.runtime.kind.value != "shared-harness":
        raise ValueError("compile_shared only handles runtime.kind=shared-harness")
    skills = []
    for sk in s.skills:
        cat, sch, leaf = sk.ref.split(".")
        skills.append(PlanSkill(name=leaf, ref=sk.ref, catalog=cat, schema_=sch, loading=sk.loading,
                                description=(skill_descriptions or {}).get(sk.ref, "")))
    return PlacementPlan(
        runtime_id=runtime_id, agent_id=agent_id, agent_name=m.name, display_name=m.display_name,
        project_key=m.project, agent_version_id=agent_version_id, semver=m.version,
        spec_hash=spec.spec_hash(), allowed_groups=sorted(set(allowed_groups)), experiment_id=experiment_id,
        model=s.model.model_dump(), prompt=prompt, skills=skills,
        tools=[t.model_dump(mode="json") for t in s.tools],
        knowledge=[k.model_dump(mode="json") for k in s.knowledge],
        harness={**resolve_harness(s.harness.profile, s.harness.overrides), "mode": s.harness.mode},
        channels=list(s.channels),
        scope=m.scope.model_dump(),
        authoring_mode=m.authoring_mode,
        skill_discovery=discovery_of(s.skills_auto_discover, [sk.ref for sk in s.skills], discovery_candidates),
        workflow=flow_of(s.workflow),
        published_at=datetime.now(timezone.utc).isoformat(),
    )


WORK_KINDS = {"agent", "tool", "llm", "code", "condition", "loop", "approval"}


def flow_of(wf) -> dict[str, Any]:
    """Spec workflow → plan block, only when a chat turn should run it as a flow: not 감독형 (folded into tools), runs
    interactively, and has at least one work node (a bare 입력 → 최종 답 sketch is not a flow)."""
    if wf is None or wf.pattern == "supervisor" or wf.run.mode == "batch":
        return {}
    if not any(n.kind in WORK_KINDS and not n.disabled for n in wf.nodes):
        return {}
    return wf.dump()


def flow_member_ids(workflow: dict[str, Any], self_id: str) -> list[str]:
    """Hub agents a flow calls (``hub://<id>`` or a bare id), excluding the agent itself."""
    out: list[str] = []
    for n in workflow.get("nodes") or []:
        t = n.get("target") or {}
        if n.get("kind") != "agent" or n.get("disabled") or t.get("source", "hub") not in ("hub", "code"):
            continue
        ref = str(t.get("ref") or "").removeprefix("hub://")
        if ref and ref not in ("self", self_id) and ref not in out:
            out.append(ref)
    return out


def member_ids(plan: "PlacementPlan") -> list[str]:
    """Every hub agent this plan calls: 감독형 tools (``a2a`` · ``hub://<id>``) + flow agent nodes — the publish Job
    pins their published plans into ``plan.members``."""
    out = flow_member_ids(plan.workflow, plan.agent_id)
    for t in plan.tools:
        ref = str(t.get("agent") or "")
        if t.get("kind") == "a2a" and ref.startswith("hub://"):
            rid = ref.removeprefix("hub://")
            if rid and rid != plan.agent_id and rid not in out:
                out.append(rid)
    return out


def discovery_of(cfg, pinned: list[str], candidates: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Plan block for ``find_skills``. Off unless the spec enables it; candidates re-filtered here (defense in depth)."""
    if cfg is None or not cfg.enabled:
        return {}
    from harness.skill_search import allowed

    c = cfg.model_dump(mode="json")
    keep = []
    for x in candidates or []:
        ref = str(x.get("ref", ""))
        if ref.count(".") != 2 or not allowed(x, scope=c["scope"], certified_only=c["certified_only"],
                                              risk_max=c["risk_max"], exclude=pinned):
            continue
        cat, sch, leaf = ref.split(".")
        keep.append({"name": x.get("name") or leaf, "ref": ref, "catalog": cat, "schema_": sch,
                     "description": str(x.get("description") or "")[:600], "risk": x.get("risk") or "read",
                     "scope": x.get("scope") or "project", "certified": True, "used_by": int(x.get("used_by") or 0)})
    return {**c, "candidates": keep[:500]}


def placement_path(volume_root: str, runtime_id: str, agent_id: str) -> str:
    return f"{volume_root}/{runtime_id}/{agent_id}.json"


def dumps(plan: PlacementPlan) -> bytes:
    return json.dumps(plan.model_dump(mode="json"), ensure_ascii=False, indent=1).encode("utf-8")
