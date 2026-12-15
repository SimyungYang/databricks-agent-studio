"""Shared harness runtime wiring — one app serves many Agent Specs selected by ``input.agent_ref``.

Framework-native entrypoint (no runtime request types): ``run_studio_turn``. Process-wide singletons are
created lazily by ``services()`` (never at import), so tests can inject fakes.
"""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncGenerator, Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from harness.placements import PlacementNotFound, VolumePlacementStore, parse_agent_ref
from harness.flow_runtime import is_flow, member_plan as plan_member
from harness.runner import (AgentAccessDenied, PromptResolver, SkillSource, TurnResult, authorize,
                            build_graph, run_flow_root, run_passthrough, run_subagent, run_turn, scoped_session,
                            user_info)

log = logging.getLogger(__name__)


class StudioError(Exception):
    def __init__(self, code: str, message: str, status: int) -> None:
        super().__init__(message)
        self.code, self.status = code, status


@dataclass
class Services:
    store: Any
    prompts: PromptResolver
    skills: SkillSource
    app_client_factory: Callable[[], Any]
    checkpointer_factory: Callable[[], Any] | None = None


def _catalog() -> str:
    return os.environ.get("AS_CATALOG", "agent_studio")


def _platform_schema() -> str:
    return os.environ.get("AS_PLATFORM_SCHEMA", "agent_platform")


@lru_cache(maxsize=1)
def _app_client():
    from databricks_agentkit import workspace_client

    return workspace_client()


_services: Services | None = None


def _pinned_store():
    """Dedicated agent app (AS_PINNED_PLAN, docs/impl-agent-apps.md): serve the one plan baked into the source."""
    rel = os.environ.get("AS_PINNED_PLAN")
    if not rel:
        return None
    from pathlib import Path

    from harness.placements import FilePlacementStore

    path = rel if os.path.isabs(rel) else str(Path(__file__).resolve().parent.parent / rel)
    return FilePlacementStore(path, os.environ.get("AS_PINNED_AGENT_ID") or None,
                              memory_store_env=os.environ.get("AGENT_MEMORY_STORE"))


def services() -> Services:
    global _services
    if _services is None:
        from harness.runner import configure_traces

        configure_traces()  # UC trace location of this runtime (대안 A) — once per process, no-op when unset
        root = f"/Volumes/{_catalog()}/{_platform_schema()}"
        from databricks_agentkit.langgraph import checkpointer

        _services = Services(
            store=_pinned_store() or VolumePlacementStore(_app_client().files, f"{root}/placements",
                                                          os.environ.get("AS_RUNTIME_ID", "rt-std-a"),
                                                          ttl_s=float(os.environ.get("AS_PLACEMENT_TTL_S", "30"))),
            prompts=PromptResolver(),
            skills=SkillSource(_app_client, mirror_root=f"{root}/skills"),
            app_client_factory=_app_client,
            checkpointer_factory=checkpointer,
        )
    return _services


def set_services(s: Services | None) -> None:
    global _services
    _services = s


async def resolve(agent_ref: str, svc: Services):
    try:
        agent_id, version = parse_agent_ref(agent_ref)
    except ValueError as e:
        raise StudioError("AGENT_REF_REQUIRED", str(e), 400) from e
    try:
        plan = await svc.store.get(agent_id)
    except PlacementNotFound as e:
        raise StudioError("AGENT_NOT_PLACED", f"{agent_ref} is not placed on this runtime", 404) from e
    if version and version != plan.semver:
        raise StudioError("AGENT_VERSION_NOT_PLACED", f"placed version is {plan.semver}", 409)
    return plan


def flow_callbacks(plan, svc: Services, user_client, channel: str, run_member) -> dict:
    """Side effects of a published flow with the caller's identity (harness.flow_runtime): members · self · model · Genie."""
    from harness import models
    from harness.genie import ask_genie
    from harness.runner import ai_text, gateway_tags

    tags = gateway_tags(plan, channel)
    solo = plan.model_copy(update={"workflow": {}})  # this agent's own ReAct loop (an agent node pointing at itself)

    async def run_self(question: str) -> str:
        return await run_member(solo, question)

    async def call_llm(model: str | None, msgs: list[dict]) -> str:
        m = models.chat_model(model or models.chain_of(plan.model)[0], plan.model, user_client, tags)
        return ai_text(await m.ainvoke(msgs))

    async def genie(space_id: str, question: str) -> str:
        return (await ask_genie(user_client, space_id, question)).as_tool_text()

    async def lookup(agent_id: str):
        try:  # a member placed on this runtime (the shared runtime reads every placement copy)
            return await svc.store.get(agent_id)
        except Exception:  # noqa: BLE001 — not placed here (agent app: only its own plan) → None
            return None

    return {"run_member": run_member, "run_self": run_self, "call_llm": call_llm, "ask_genie": genie, "lookup": lookup}


async def run_studio_turn(*, agent_ref: str, messages: list[dict], session_id: str,
                          workspace_client_for: Callable[[str], Any], channel: str = "hub-chat",
                          result: TurnResult, svc: Services | None = None,
                          resume: Any = None) -> AsyncGenerator[Any, None]:
    svc = svc or services()
    plan = await resolve(agent_ref, svc)
    user_client = workspace_client_for("user")
    user = await asyncio.to_thread(user_info, user_client)
    try:
        authorize(plan, user)
    except AgentAccessDenied as e:
        raise StudioError("AGENT_ACCESS_DENIED", "이 에이전트를 쓸 권한이 없습니다 — 허브에서 접근을 요청하세요",
                          403) from e
    if plan.harness.get("mode") == "passthrough":
        from harness.omnigent import skill_files_reader

        async for event in run_passthrough(plan, messages=messages, session_id=session_id, user=user,
                                           user_client=user_client, channel=channel, result=result,
                                           app_client=svc.app_client_factory(),
                                           skill_files=skill_files_reader(svc.app_client_factory(), svc.skills.mirror_root)):
            yield event
        return

    async def run_member(sub, question: str) -> str:
        """A placed agent as a part of this turn: same user, child span, no sub-agents of its own (depth 1)."""
        text = await asyncio.to_thread(svc.prompts.text, sub)
        g = await build_graph(sub, text, user_client, svc.skills, checkpointer=None, subagents=None, groups=user.groups,
                              app_client=svc.app_client_factory(), user_email=user.email, channel=channel)
        return await run_subagent(sub, g, question)

    async def subagent(agent_id: str, question: str) -> str:
        """Another placed agent as a tool: same user, same runtime, child span (depth 1)."""
        from harness.flow_runtime import member_allowed

        sub = plan_member(plan, agent_id) or await resolve(agent_id, svc)
        if not member_allowed(sub, user.groups):
            return f"하위 에이전트 {sub.display_name} 를 쓸 권한이 없습니다"
        return await run_member(sub, question)

    if is_flow(plan):  # 순차 · 병렬 후 합치기 · 넘기기 · 검토 후 고치기 · 그래프 (T190D2) — same engine as the preview
        async for event in run_flow_root(plan, messages=messages, session_id=session_id, user=user, channel=channel,
                                         result=result, **flow_callbacks(plan, svc, user_client, channel, run_member)):
            yield event
        return

    prompt_text = await asyncio.to_thread(svc.prompts.text, plan)
    question = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "") if messages else ""
    if plan.memory and question:  # auto recall: relevant long-term memories of this user as a prompt block
        from harness import memory_tools

        mc = memory_tools.make_client(plan.memory, svc.app_client_factory(), user.email, plan.project_key)
        if mc is not None and mc.cfg.auto_recall:
            prompt_text += await asyncio.to_thread(memory_tools.recall_context, mc, str(question))
    use_session = bool(plan.harness.get("session_memory", True))
    cp = svc.checkpointer_factory() if (svc.checkpointer_factory and use_session) else None
    graph = await build_graph(plan, prompt_text, user_client, svc.skills, checkpointer=cp, subagents=subagent,
                              groups=user.groups, app_client=svc.app_client_factory(), user_email=user.email,
                              channel=channel)
    thread = None
    if cp is not None:
        from databricks_agentkit.langgraph.session_store import thread_config

        thread = thread_config(scoped_session(plan, session_id), user.email)
    result.status = "completed"
    async for event in run_turn(plan, graph=graph, messages=messages, session_id=session_id, user=user,
                                channel=channel, thread_config=thread, result=result, resume=resume):
        yield event
