"""Configurable harness — one verified LangGraph harness runs any placement plan (plan 7.5 · 7.6).

Tenant isolation rules enforced here (not by the model):
- tools · skills · model calls use the **request user's** WorkspaceClient (OBO); the app SP only reads
  the published plan, the prompt registry and writes traces
- the caller's groups must intersect ``plan.allowed_groups``
- trace destination is chosen per root span (``start_span(trace_destination=…)``, POC-22) — never via
  the global ``set_destination``, which loses traces under concurrency
- the MCP tool allowlist (``include_tools``) is applied before the model sees any tool
"""

from __future__ import annotations

import asyncio
import os
import logging
import time
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

import mlflow
from mlflow.entities import SpanType
from mlflow.entities.trace_location import MlflowExperimentLocation

from harness.plan import PlacementPlan, PlanSkill

log = logging.getLogger(__name__)


class AgentAccessDenied(PermissionError):
    code = "AGENT_ACCESS_DENIED"


# ── authorization ───────────────────────────────────────────────────────────────
@dataclass(frozen=True)
class UserInfo:
    email: str
    groups: frozenset[str]


def user_info(user_client) -> UserInfo:
    me = user_client.current_user.me()
    return UserInfo(email=me.user_name or "", groups=frozenset(g.display for g in (me.groups or []) if g.display))


def authorize(plan: PlacementPlan, user: UserInfo) -> None:
    # dedicated agent app: Databricks Apps already enforced CAN_USE on the caller (the app ACL is the source,
    # changed by the publish stage / share approval without a redeploy) — docs/impl-agent-apps.md 9장
    if os.environ.get("AS_AUTHZ") == "app_acl" and os.environ.get("AS_PINNED_PLAN"):
        return
    if not (user.groups & set(plan.allowed_groups)):
        raise AgentAccessDenied(f"{user.email} is not in {plan.allowed_groups}")


# ── prompt ──────────────────────────────────────────────────────────────────────
class PromptResolver:
    """Loads ``prompts:/…@production`` with a TTL cache; falls back to the publish-time snapshot."""

    def __init__(self, ttl_s: float = 300.0, loader: Callable[[str], str] | None = None) -> None:
        self.ttl_s = ttl_s
        self._cache: dict[str, tuple[float, str]] = {}
        self._loader = loader or self._load

    @staticmethod
    def _load(uri: str) -> str:
        mlflow.set_registry_uri("databricks-uc")
        # link_to_model=False: linking writes to the prompt ("create/update prompt" PERMISSION_DENIED for a
        # read-only runtime SP). Reading by alias needs only USE CATALOG · USE SCHEMA · EXECUTE.
        return mlflow.genai.load_prompt(uri, link_to_model=False).format()

    def text(self, plan: PlacementPlan) -> str:
        uri = plan.prompt.uri
        if not uri:
            return plan.prompt.text_snapshot
        hit = self._cache.get(uri)
        if hit and time.monotonic() - hit[0] < self.ttl_s:
            return hit[1]
        try:
            text = self._loader(uri)
        except Exception as e:  # noqa: BLE001 — registry unreachable → published snapshot
            log.warning("prompt load failed for %s: %s — using snapshot", uri, e)
            text = plan.prompt.text_snapshot
        self._cache[uri] = (time.monotonic(), text)
        return text


def uc_trace_mode() -> bool:
    """대안 A (리드 결정 2026-12-11): one UC trace location per runtime. mlflow 3.18 routes to UC only through the
    process-wide active experiment (a per-span destination is ignored for UC — PoC in docs/impl-ui-v2.md), so the
    runtime sets its UC-linked experiment once at start (``AS_TRACE_EXPERIMENT_ID``) and agents are told apart
    by trace tags (agent_studio.agent_id · project · stage). Off unless the env is set."""
    return bool(os.environ.get("AS_TRACE_EXPERIMENT_ID"))


def configure_traces() -> None:
    """Call once at runtime start (never per request — set_destination/set_experiment rebuild the provider)."""
    if uc_trace_mode():
        mlflow.set_experiment(experiment_id=os.environ["AS_TRACE_EXPERIMENT_ID"])


def root_destination(plan: PlacementPlan):
    """Experiment per agent (current) or the runtime's global UC location (None = active experiment)."""
    return None if uc_trace_mode() else MlflowExperimentLocation(plan.experiment_id)


def system_prompt(plan: PlacementPlan, prompt_text: str) -> str:
    """Fixed order (plan 4.4 context.order): fixed instructions → skill list → tool hints."""
    parts = [prompt_text.strip()]
    scope = plan.scope or {}
    if scope.get("allowed") or scope.get("forbidden"):
        lines = ["", "## 업무 범위"]
        lines += [f"- 하는 일: {x}" for x in scope.get("allowed", [])]
        lines += [f"- 하지 않는 일: {x} (요청받으면 정중히 거절하고 담당 창구를 안내)" for x in scope.get("forbidden", [])]
        parts.append("\n".join(lines))
    listed = plan.skills[: int(plan.harness.get("max_skills_listed", 10))]
    disc = plan.skill_discovery or {}
    if disc.get("enabled"):
        parts.append("\n".join(["", "## 스킬 찾기",
                                 f"아래 목록에 없는 업무 요령이 필요하면 `find_skills` 로 사내 스킬을 찾은 뒤 `load_skill` 로 불러오세요. "
                                 f"한 답에 최대 {disc.get('max_loads', 3)}개까지 불러올 수 있습니다."]))
    if listed:
        lines = ["", "## 사용 가능한 스킬",
                 "필요할 때 `load_skill` 도구로 본문을 불러와 그 절차를 따르세요. 목록에 없는 스킬은 쓸 수 없습니다."]
        lines += [f"- {s.name}: {s.description}" for s in listed]
        parts.append("\n".join(lines))
    return "\n".join(parts)


# ── skills ──────────────────────────────────────────────────────────────────────
class SkillSource:
    """Skill body loader: Skills MCP with the user token first (POC-24), Files API (app SP) fallback."""

    def __init__(self, app_client_factory: Callable[[], Any], mirror_root: str | None = None) -> None:
        self.app_client_factory = app_client_factory
        self.mirror_root = mirror_root

    async def load(self, plan: PlacementPlan, name: str, user_client, extra: PlanSkill | None = None) -> str:
        skill = extra or next((s for s in plan.skills if s.name == name or s.ref == name), None)
        if skill is None:
            raise LookupError(f"skill '{name}' is not attached to this agent")
        try:
            return await _skills_mcp_load(user_client, skill.catalog, skill.schema_, skill.ref)
        except Exception as e:  # noqa: BLE001
            log.info("skills MCP load failed (%s) — Files API fallback", type(e).__name__)
        from harness.skillfiles import read_skill_file

        return await asyncio.to_thread(read_skill_file, self.app_client_factory(), catalog=skill.catalog,
                                       schema=skill.schema_, name=skill.name, mirror_root=self.mirror_root)


    async def files(self, plan: PlacementPlan, name: str, paths: list[str], user_client) -> str:
        skill = next((s for s in plan.skills if s.name == name or s.ref == name), None)
        if skill is None:
            raise LookupError(f"skill '{name}' is not attached to this agent")
        return await _skills_mcp_call(user_client, skill.catalog, skill.schema_, "get_skill_files",
                                      {"full_name": skill.ref, "paths": paths})


# Skills MCP allowlist (every path — shared runtime, code export template, Omnigent bundle): read tools only.
# Skills MCP also lists per-skill tools with dots and write tools (create · update · delete) → model 400 / risk.
SKILLS_MCP_ALLOWED = ("load_skill", "get_skill_files")


async def _skills_mcp_call(user_client, catalog: str, schema: str, tool: str, args: dict) -> str:
    from databricks_langchain import DatabricksMCPServer
    from langchain_mcp_adapters.sessions import create_session

    if tool not in SKILLS_MCP_ALLOWED:
        raise PermissionError(f"skills MCP tool '{tool}' is not allowed")
    host = user_client.config.host.rstrip("/")
    server = DatabricksMCPServer(name="skills", url=f"{host}/ai-gateway/skills/?schema={catalog}.{schema}",
                                 workspace_client=user_client, timeout=60.0)
    async with create_session(server.to_connection_dict()) as sess:
        await sess.initialize()
        r = await sess.call_tool(tool, args)
        if r.isError or not r.content:
            raise RuntimeError("skills MCP returned an error")
        return "\n".join(getattr(c, "text", "") for c in r.content)


async def _skills_mcp_load(user_client, catalog: str, schema: str, full_name: str) -> str:
    return await _skills_mcp_call(user_client, catalog, schema, "load_skill", {"full_name": full_name})


# ── tools ───────────────────────────────────────────────────────────────────────
def mcp_url(host: str, service: str) -> str:
    return f"{host.rstrip('/')}/ai-gateway/mcp-services/{service}"


def function_mcp_url(host: str, full_name: str) -> str:
    """Managed MCP endpoint of one UC function (docs: UC functions MCP server, workspace endpoint)."""
    cat, sch, fn = full_name.split(".")
    return f"{host.rstrip('/')}/api/2.0/mcp/functions/{cat}/{sch}/{fn}"


def rename_function_tools(tools: list, tool_id: str, spec_tool: dict) -> list:
    """The function server returns one tool; it takes the Spec tool id as its name so approval gating
    (``approval: ask`` → interrupt_on[id]) and the allowlist speak about the same name."""
    out = []
    for t in tools[:1]:
        t.name = tool_id
        if spec_tool.get("description"):
            t.description = spec_tool["description"]
        out.append(t)
    return out


def filter_allowed(tools: list, include: list[str]) -> list:
    allowed = set(include)
    return [t for t in tools if t.name in allowed]


SubagentRunner = Callable[[str, str], Any]  # (agent_id, question) -> awaitable[str]


def _safe_name(prefix: str, raw: str) -> str:
    import re

    return (prefix + re.sub(r"[^a-zA-Z0-9_]", "_", raw))[:60]


async def build_tools(plan: PlacementPlan, user_client, skills: SkillSource,
                      subagents: SubagentRunner | None = None, groups: frozenset[str] = frozenset(),
                      app_client=None, user_email: str = "", tags: dict[str, str] | None = None) -> list:
    from databricks_langchain import DatabricksMCPServer, DatabricksMultiServerMCPClient
    from langchain_core.tools import StructuredTool

    from harness.genie import ask_genie

    tools: list = []
    for t in plan.tools:
        if t["kind"] == "genie_agent":  # Genie Agent (space) through the conversation API, user identity
            space = t["space_id"]

            async def _genie(question: str, _space=space) -> str:
                return (await ask_genie(user_client, _space, question)).as_tool_text()

            tools.append(StructuredTool.from_function(
                coroutine=_genie, name=_safe_name("", t["id"]),
                description=t.get("description") or "정형 데이터 질문을 Genie Agent 에 묻고 답 · 근거 SQL 을 받는다"))
        elif t["kind"] == "a2a" and str(t.get("agent", "")).startswith("hub://"):
            if subagents is None:
                continue  # nested sub-agents do not get their own sub-agents (depth 1)
            target = t["agent"].removeprefix("hub://")

            async def _sub(question: str, _target=target) -> str:
                return await subagents(_target, question)

            tools.append(StructuredTool.from_function(
                coroutine=_sub, name=_safe_name("ask_", t["id"]),
                description=t.get("description") or "다른 에이전트에게 하위 작업을 맡기고 답을 받는다"))
    servers, include = [], {}
    host = user_client.config.host
    for t in plan.tools:
        if t["kind"] == "mcp_service":
            if t.get("auth", "user") != "user":
                raise ValueError("shared runtime serves user-auth tools only (R03)")
            from harness.models import gateway_headers  # same request tags as the model calls (usage · budgets)

            servers.append(DatabricksMCPServer(name=t["id"], url=mcp_url(host, t["service"]),
                                               workspace_client=user_client, timeout=120.0,
                                               headers=gateway_headers(tags) or None))
            include[t["id"]] = t.get("include_tools") or []
        elif t["kind"] == "uc_function":  # managed MCP for ONE UC function, caller identity (UC EXECUTE governs)
            if t.get("auth", "user") != "user":
                raise ValueError("shared runtime serves user-auth tools only (R03)")
            servers.append(DatabricksMCPServer(name=t["id"], url=function_mcp_url(host, t["function"]),
                                               workspace_client=user_client, timeout=120.0))
            include[t["id"]] = None  # the per-function server exposes exactly that function
    if servers:
        client = DatabricksMultiServerMCPClient(servers, handle_tool_errors=True)
        for s in servers:
            got = await client.get_tools(server_name=s.name)
            if include[s.name] is None:
                tools.extend(rename_function_tools(got, s.name, next(t for t in plan.tools if t["id"] == s.name)))
            else:  # Gateway MCP 서비스 — 429 재시도 · 정책 차단 이유 · 로그인 안내 (harness.gateway_errors)
                from harness.gateway_errors import guard_tool

                svc = next(t["service"] for t in plan.tools if t["id"] == s.name)
                tools.extend(guard_tool(x, service=svc, host=host) for x in filter_allowed(got, include[s.name]))

    disc = plan.skill_discovery or {}
    turn = None
    if disc.get("enabled"):
        from harness.skill_search import DiscoveryTurn

        turn = DiscoveryTurn(disc, [s.ref for s in plan.skills] + [s.name for s in plan.skills])

        async def _find_skills(query: str, k: int = 5) -> str:
            with mlflow.start_span(name="skill.find", span_type=SpanType.RETRIEVER) as sp:
                sp.set_inputs({"query": query, "k": k})
                hits = turn.find(query, k)
                sp.set_outputs({"skills": [h["name"] for h in hits]})
                if not hits:
                    return "맞는 스킬이 없습니다. 스킬 없이 답하세요."
                return "\n".join(f"- {h['name']}: {h['description']}" for h in hits)

        tools.append(StructuredTool.from_function(
            coroutine=_find_skills, name="find_skills",
            description="사내 스킬 라이브러리에서 이 질문에 맞는 업무 요령(스킬)을 찾는다. query = 할 일을 짧게. "
                        "찾은 스킬은 load_skill(name) 으로 불러와 따른다"))

    if plan.skills or turn is not None:
        async def _load_skill(name: str) -> str:
            pinned = next((s for s in plan.skills if s.name == name or s.ref == name), None)
            if pinned is None and turn is not None:  # auto discovery path (C 혼합) — only what find_skills returned
                c = turn.resolve(name)
                extra = PlanSkill(name=c["name"], ref=c["ref"], catalog=c["catalog"], schema_=c["schema_"],
                                  description=c.get("description", ""))
                with mlflow.start_span(name="skill.auto_load", span_type=SpanType.TOOL) as sp:
                    sp.set_inputs({"name": c["name"]})
                    sp.set_attributes({"agent_studio.skill_ref": c["ref"], "agent_studio.skill_auto": True})
                    body = await skills.load(plan, c["ref"], user_client, extra=extra)
                    sp.set_outputs({"chars": len(body)})
                try:
                    mlflow.update_current_trace(tags={"agent_studio.auto_skills": ",".join(turn.loaded)[:500]})
                except Exception:  # noqa: BLE001 — tagging is best effort
                    pass
                return body
            with mlflow.start_span(name="skill.load", span_type=SpanType.TOOL) as sp:
                sp.set_inputs({"name": name})
                body = await skills.load(plan, name, user_client)
                sp.set_outputs({"chars": len(body)})
                return body

        async def _get_skill_files(name: str, path: str) -> str:
            with mlflow.start_span(name="skill.files", span_type=SpanType.TOOL) as sp:
                sp.set_inputs({"name": name, "path": path})
                body = await skills.files(plan, name, [path], user_client)
                sp.set_outputs({"chars": len(body)})
                return body

        names = ", ".join(s.name for s in plan.skills)
        tools.append(StructuredTool.from_function(
            coroutine=_load_skill, name="load_skill",
            description=f"스킬의 본문(SKILL.md)을 불러온다. name 은 다음 중 하나: {names or '(없음)'}"
                        + (" 또는 find_skills 가 돌려준 이름" if turn is not None else "")))
        tools.append(StructuredTool.from_function(
            coroutine=_get_skill_files, name="get_skill_files",
            description="스킬 본문이 가리키는 보조 파일(예: references/xxx.md)을 읽는다. name 은 스킬 이름, path 는 스킬 폴더 기준 경로"))
    if plan.knowledge:  # document blocks → search_documents (ACL from the verified caller groups, never the model)
        from harness import engines, knowledge, models  # engine per block (AI Search · Lakebase Search), same tool

        tools += engines.langchain_tools(plan.knowledge, user_client, groups,
                                         rewriter=knowledge.model_rewriter(user_client, models.chain_of(plan.model)[0]))
    if plan.memory and app_client is not None and user_email:  # long-term memory: actor = verified email (fixed)
        from harness import memory_tools

        tools += memory_tools.langchain_tools(plan.memory, app_client, user_email, plan.project_key)
    return tools


# ── agent ───────────────────────────────────────────────────────────────────────
def gateway_tags(plan: PlacementPlan, channel: str = "hub-chat") -> dict[str, str]:
    """Unity AI Gateway request tags (keys use ``_`` — the usage table is queried as ``request_tags['agent_studio_agent']``).
    Same values as the trace tags, so cost (gateway usage) and quality (UC traces) join on agent · version · channel."""
    preview = plan.agent_id.endswith("~preview")
    return {"agent_studio_agent": plan.agent_name, "agent_studio_agent_id": plan.agent_id.removesuffix("~preview"),
            "agent_studio_version": plan.semver, "agent_studio_channel": channel or "hub-chat",
            "agent_studio_project": plan.project_key, "agent_studio_stage": "preview" if preview else "published",
            "agent_studio_runtime": plan.runtime_id}


def build_model(plan: PlacementPlan, user_client, tags: dict[str, str] | None = None):
    from harness import models  # model.mode: project_default · fixed · auto_tier → first service of the chain

    return models.primary(plan.model, user_client, tags)


def tool_limits(plan: PlacementPlan, tool_names: list[str]) -> dict[str, int]:
    """Per-tool run limits (plan 4.4 loop.tool_call_limits). Polling tools get ``poll_call_limit``."""
    h = plan.harness
    base = int(h["tool_call_limit"])
    poll = int(h.get("poll_call_limit", base))
    return {n: (poll if n.endswith("_poll_response") else base) for n in tool_names}


def build_middleware(plan: PlacementPlan, tool_names: list[str]) -> list:
    from langchain.agents.middleware import ModelCallLimitMiddleware, ToolCallLimitMiddleware

    h = plan.harness
    mw = [ModelCallLimitMiddleware(run_limit=int(h["model_call_limit"]), exit_behavior="end")]
    mw += [ToolCallLimitMiddleware(tool_name=n, run_limit=lim) for n, lim in tool_limits(plan, tool_names).items()]
    return mw


async def build_graph(plan: PlacementPlan, prompt_text: str, user_client, skills: SkillSource, checkpointer=None,
                      subagents: SubagentRunner | None = None, groups: frozenset[str] = frozenset(),
                      app_client=None, user_email: str = "", channel: str = "hub-chat"):
    from langchain.agents import create_agent

    tags = gateway_tags(plan, channel)
    tools = await build_tools(plan, user_client, skills, subagents, groups, app_client, user_email, tags)
    middleware = build_middleware(plan, [t.name for t in tools])
    from harness import models  # agent-level model fallbacks (after the Gateway service's own fallbacks)

    middleware += models.fallback_middleware(plan.model, user_client, tags)
    gated = approval_tools(plan)
    if gated:
        from langchain.agents.middleware import HumanInTheLoopMiddleware

        middleware.insert(0, HumanInTheLoopMiddleware(
            interrupt_on={n: {"allowed_decisions": ["approve", "reject"]} for n in gated}))
    return create_agent(model=build_model(plan, user_client, tags), tools=tools,
                        system_prompt=system_prompt(plan, prompt_text), middleware=middleware,
                        checkpointer=checkpointer)


def approval_tools(plan: PlacementPlan) -> list[str]:
    """Tool names that must pause for a human decision.

    Spec ``approval: ask`` always gates (R06 adds it to write · external tools); profile ``hitl_policy=all_tools``
    gates every tool."""
    policy = plan.harness.get("hitl_policy", "risky_tools")
    names: list[str] = []
    for t in plan.tools:
        if t.get("approval") == "ask" or policy == "all_tools":
            names += list(t.get("include_tools") or [t["id"]])
    return names


def ai_text(message) -> str:
    """Answer text only — reasoning blocks (Claude 5.x, incl. the legacy serialized form) are dropped."""
    from databricks_agentkit.langgraph.messages import _split

    _reasoning, text = _split(getattr(message, "content", ""))
    if isinstance(text, str):
        return text
    if isinstance(text, list):
        return "".join(b if isinstance(b, str) else (b.get("text") or "") for b in text
                       if isinstance(b, str) or (isinstance(b, dict) and b.get("type") == "text"))
    return ""


def recursion_limit(plan: PlacementPlan) -> int:
    """LangGraph super-step budget. Middleware hooks add graph nodes per model call, so the budget is
    derived from the model-call limit (the real bound, enforced by ModelCallLimitMiddleware with
    exit_behavior=end) rather than max_steps × 2, which tripped GraphRecursionError at 51 in the slice."""
    h = plan.harness
    return max(int(h["max_steps"]) * 2 + 1, int(h["model_call_limit"]) * 8 + 10)


def scoped_session(plan: PlacementPlan, session_id: str) -> str:
    """Session ids are namespaced per agent so two agents never share a checkpoint thread."""
    return f"{plan.agent_id}:{session_id}"


@dataclass
class TurnResult:
    trace_id: str | None = None
    answer: str = ""
    messages: list = field(default_factory=list)
    status: str = "completed"  # completed | interrupted (waiting for a human decision)
    interrupts: list = field(default_factory=list)


async def run_turn(plan: PlacementPlan, *, graph, messages: list[dict], session_id: str, user: UserInfo,
                   channel: str = "hub-chat", thread_config: dict | None = None,
                   result: TurnResult | None = None, resume: Any = None) -> AsyncIterator[tuple[str, Any]]:
    """Yield native LangGraph stream events inside one root span routed to the agent's experiment.

    ``resume`` (HITL) continues a paused thread: ``{"decisions": [{"type": "approve"}]}`` or
    ``{"decisions": [{"type": "reject", "message": "…"}]}`` — same session, new invocation, fresh user token.
    """
    result = result if result is not None else TurnResult()
    config = dict(thread_config or {"configurable": {"thread_id": scoped_session(plan, session_id)}})
    config["recursion_limit"] = recursion_limit(plan)
    question = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
    with mlflow.start_span(name=f"agent:{plan.agent_name}", span_type=SpanType.AGENT,
                           trace_destination=root_destination(plan)) as root:
        result.trace_id = root.trace_id
        mlflow.update_current_trace(
            tags={"agent_studio.agent_id": plan.agent_id, "agent_studio.agent": plan.agent_name,
                  "agent_studio.version": plan.semver, "agent_studio.project": plan.project_key,
                  "agent_studio.runtime": plan.runtime_id, "agent_studio.channel": channel,
                  "agent_studio.spec_hash": plan.spec_hash[:16], "agent_studio.authoring_mode": plan.authoring_mode,
                  "agent_studio.stage": "preview" if plan.agent_id.endswith("~preview") else "published"},
            user=user.email, session_id=scoped_session(plan, session_id),
            request_preview=str(question)[:500])
        root.set_inputs({"messages": messages, "agent_ref": plan.ref})
        last_ai = ""
        if resume is not None:
            from langgraph.types import Command

            graph_input: Any = Command(resume=resume)
        else:
            graph_input = {"messages": messages}
        async for mode, payload in graph.astream(graph_input, config=config, stream_mode=["updates", "messages"]):
            if mode == "updates" and isinstance(payload, dict) and payload.get("__interrupt__"):
                result.status = "interrupted"
                result.interrupts = [{"id": i.id, "value": i.value} for i in payload["__interrupt__"]]
            elif mode == "updates":
                for node in (payload or {}).values():
                    for msg in (node or {}).get("messages", []) if isinstance(node, dict) else []:
                        if getattr(msg, "type", "") == "ai" and not getattr(msg, "tool_calls", None):
                            text = ai_text(msg)
                            if text:
                                last_ai = text
            yield mode, payload
        result.answer = last_ai
        root.set_outputs({"answer": last_ai})
        mlflow.update_current_trace(response_preview=last_ai[:500])



async def run_subagent(plan: PlacementPlan, graph, question: str) -> str:
    """Run a placed agent as a tool of another agent — a child span inside the caller's trace (no own trace)."""
    with mlflow.start_span(name=f"subagent:{plan.agent_name}", span_type=SpanType.AGENT) as sp:
        sp.set_inputs({"question": question, "agent_ref": plan.ref})
        last = ""
        config = {"recursion_limit": recursion_limit(plan), "configurable": {"thread_id": f"sub:{plan.agent_id}"}}
        async for mode, payload in graph.astream({"messages": [{"role": "user", "content": question}]},
                                                 config=config, stream_mode=["updates"]):
            for node in (payload or {}).values():
                for msg in (node or {}).get("messages", []) if isinstance(node, dict) else []:
                    if getattr(msg, "type", "") == "ai" and not getattr(msg, "tool_calls", None):
                        last = ai_text(msg) or last
        sp.set_outputs({"answer": last[:2000]})
        return last


_passthrough_conversations: dict[str, str] = {}  # scoped session → Genie conversation / Omnigent session id


async def run_passthrough(plan: PlacementPlan, *, messages: list[dict], session_id: str, user: UserInfo,
                          user_client, channel: str = "hub-chat", result: TurnResult | None = None,
                          app_client=None, skill_files=None) -> AsyncIterator[tuple[str, Any]]:
    """harness.mode=passthrough — question → Genie Agent | Omnigent session → answer, no model call.

    Same root span · trace tags · feedback flow as a modelled turn; the source id (Genie conversation ·
    Omnigent session) is a span attribute. ``app_client`` = runtime SP client (Omnigent ``auth: app``)."""
    from langchain_core.messages import AIMessage, AIMessageChunk

    result = result if result is not None else TurnResult()
    tool = plan.tools[0]
    question = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
    key = scoped_session(plan, session_id)
    with mlflow.start_span(name=f"agent:{plan.agent_name}", span_type=SpanType.AGENT,
                           trace_destination=root_destination(plan)) as root:
        result.trace_id = root.trace_id
        mlflow.update_current_trace(
            tags={"agent_studio.agent_id": plan.agent_id, "agent_studio.agent": plan.agent_name,
                  "agent_studio.version": plan.semver, "agent_studio.project": plan.project_key,
                  "agent_studio.runtime": plan.runtime_id, "agent_studio.channel": channel,
                  "agent_studio.mode": "passthrough", "agent_studio.spec_hash": plan.spec_hash[:16],
                  "agent_studio.authoring_mode": plan.authoring_mode, "agent_studio.source": tool["kind"]},
            user=user.email, session_id=key, request_preview=str(question)[:500])
        root.set_inputs({"messages": messages, "agent_ref": plan.ref})
        if tool["kind"] == "omnigent_session":
            from harness.omnigent import OmnigentClient, build_bundle

            client = OmnigentClient(app_client if tool.get("auth") == "app" and app_client is not None else user_client)
            sid = _passthrough_conversations.get(key)
            if sid is None:
                bundle = await build_bundle(plan, tool, skill_files)
                sid = await client.create_session(bundle, title=f"{plan.agent_name}:{user.email}"[:120])
                _passthrough_conversations[key] = sid
            ans = await client.turn(sid, str(question), timeout_s=int(tool.get("timeout_s", 300)))
            text = ans.text or "(Omnigent 세션이 답을 주지 않았습니다)"
            root.set_attributes({"omnigent.session_id": sid})
        else:
            from harness.genie import ask_genie

            ans = await ask_genie(user_client, tool["space_id"], str(question), _passthrough_conversations.get(key))
            if ans.conversation_id:
                _passthrough_conversations[key] = ans.conversation_id
            text = ans.as_tool_text()
            root.set_attributes({"genie.conversation_id": ans.conversation_id or ""})
        yield "messages", (AIMessageChunk(content=text, id="passthrough"), {})
        yield "updates", {tool["kind"]: {"messages": [AIMessage(content=text, id="passthrough")]}}
        result.answer = text
        root.set_outputs({"answer": text[:2000]})
        mlflow.update_current_trace(response_preview=text[:500])


async def run_flow_root(plan: PlacementPlan, *, messages: list[dict], session_id: str, user: UserInfo,
                        channel: str = "hub-chat", result: TurnResult | None = None,
                        **callbacks) -> AsyncIterator[tuple[str, Any]]:
    """A published flow (순차 · 병렬 · 넘기기 · 검토 · 그래프 — ``harness.flow_runtime``) inside the same root span · trace
    tags · feedback flow as a modelled turn. ``callbacks`` = run_member · run_self · call_llm · ask_genie · lookup."""
    from harness.flow_runtime import stream_flow

    result = result if result is not None else TurnResult()
    question = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
    with mlflow.start_span(name=f"agent:{plan.agent_name}", span_type=SpanType.AGENT,
                           trace_destination=root_destination(plan)) as root:
        result.trace_id = root.trace_id
        mlflow.update_current_trace(
            tags={"agent_studio.agent_id": plan.agent_id, "agent_studio.agent": plan.agent_name,
                  "agent_studio.version": plan.semver, "agent_studio.project": plan.project_key,
                  "agent_studio.runtime": plan.runtime_id, "agent_studio.channel": channel,
                  "agent_studio.mode": "flow", "agent_studio.flow_pattern": str(plan.workflow.get("pattern") or "custom"),
                  "agent_studio.spec_hash": plan.spec_hash[:16], "agent_studio.authoring_mode": plan.authoring_mode,
                  "agent_studio.stage": "preview" if plan.agent_id.endswith("~preview") else "published"},
            user=user.email, session_id=scoped_session(plan, session_id), request_preview=str(question)[:500])
        root.set_inputs({"messages": messages, "agent_ref": plan.ref})
        async for ev in stream_flow(plan, question=str(question), result=result, groups=user.groups, **callbacks):
            yield ev
        root.set_outputs({"answer": result.answer[:2000]})
        mlflow.update_current_trace(response_preview=result.answer[:500])
