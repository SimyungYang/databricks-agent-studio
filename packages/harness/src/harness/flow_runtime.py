"""Published flows in a chat turn (T190D2) — 순차 · 병렬 후 합치기 · 넘기기 · 검토 후 고치기 · 그래프.

The shell preview and the Jobs (예약 · 배치) already run ``agent_spec.workflow`` flows; this module lets the harness
runtime run the same flow for a hub chat with the **caller's** identity (OBO), using the same engine
(``harness.flow_engine``). 감독형 is not handled here — its members are folded into the lead's tools.

Callbacks (no app SP on any data path):
- agent node → a hub agent: its plan is pinned in ``plan.members`` (publish Job) or placed on this runtime; the caller
  must be in its allowed groups; it runs as a child span of this turn (same as a 감독형 sub-agent)
  · ``self`` → this agent's own ReAct loop · genie → Genie conversation API
- 모델 호출 node · 조건 판정 → Unity AI Gateway model service with request tags
- tool · SQL · 사람 확인 nodes → not run in a chat turn yet (the node fails with a clear reason — never auto-approve)

Events: the final answer is streamed as one AI message (same shape as ``run_passthrough``); every node is a span.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import mlflow
from mlflow.entities import SpanType

from harness.plan import PlacementPlan

log = logging.getLogger(__name__)

# (member plan, question) → answer — the runtime builds the member's graph with the caller's client
MemberRunner = Callable[[PlacementPlan, str], Awaitable[str]]
PlanLookup = Callable[[str], Awaitable[PlacementPlan | None]]

NOT_IN_CHAT = {
    "tool": "도구 노드는 대화형 게시본에서 아직 돌지 않습니다 — 모델 호출 노드에 도구를 붙이거나 미리보기 · 예약 실행을 쓰세요",
    "sql": "SQL 코드 노드는 대화형 게시본에서 아직 돌지 않습니다 — 미리보기 · 예약 실행에서 돕니다",
    "approval": "사람 확인 노드는 대화형 게시본에서 아직 돌지 않습니다 — 예약 · 배치 실행에서 돕니다",
}
JUDGE_SYS = "질문에 '예' 또는 '아니오' 한 단어로만 답하세요."


def is_flow(plan: PlacementPlan) -> bool:
    return bool(plan.workflow and plan.workflow.get("nodes"))


def member_allowed(member: PlacementPlan, groups: frozenset[str]) -> bool:
    """Flow members are checked by group here even inside an agent app (the app ACL only covers the app's own agent).
    A member open to all users carries the all-users group in its allowed groups."""
    allowed = set(member.allowed_groups)
    return bool(groups & allowed) or "users" in allowed


def yes(answer: str) -> bool:
    a = (answer or "").strip().lower().strip("'\".。 ")
    return a.startswith(("예", "네", "yes", "true", "통과", "맞"))


def member_plan(plan: PlacementPlan, ref: str) -> PlacementPlan | None:
    raw = plan.members.get(ref)
    return PlacementPlan.model_validate(raw) if raw else None


async def run_flow_turn(plan: PlacementPlan, *, question: str, groups: frozenset[str], run_member: MemberRunner,
                        run_self: Callable[[str], Awaitable[str]], call_llm: Callable[[str | None, list[dict]], Awaitable[str]],
                        ask_genie: Callable[[str, str], Awaitable[str]], lookup: PlanLookup | None = None,
                        events: list[dict] | None = None) -> dict:
    """Run the plan's flow once → {"ok", "answer", "error"?, "node"?, "calls", "ms"}. ``events`` collects engine events."""
    from agent_spec.workflow import Workflow

    from harness.flow_engine import FlowError, run_flow

    wf = Workflow.model_validate(plan.workflow)

    async def call_agent(node, text: str) -> dict:
        t = node.target
        ref = (t.ref if t else "").removeprefix("hub://")
        with mlflow.start_span(name=f"flow.agent:{node.id}", span_type=SpanType.AGENT) as sp:
            sp.set_inputs({"node": node.id, "target": t.model_dump() if t else None, "input": text[:4000]})
            if t is None or not ref:
                raise FlowError(node.id, "맡길 에이전트가 정해지지 않았습니다")
            if t.source == "genie":
                ans = await ask_genie(ref.removeprefix("genie://"), text)
            elif t.source == "a2a":
                raise FlowError(node.id, "외부 에이전트는 대화형 게시본 흐름에서 아직 부를 수 없습니다")
            elif ref in ("self", plan.agent_id.removesuffix("~preview")):
                ans = await run_self(text)
            else:
                m = member_plan(plan, ref) or (await lookup(ref) if lookup else None)
                if m is None:
                    raise FlowError(node.id, f"'{t.name or ref}' 에이전트의 게시본을 찾지 못했습니다 — 이 에이전트를 다시 게시하세요")
                if not member_allowed(m, groups):
                    raise FlowError(node.id, f"'{m.display_name}' 에이전트를 쓸 권한이 없습니다 — 허브에서 접근을 요청하세요")
                ans = await run_member(m, text)
            sp.set_outputs({"answer": (ans or "")[:4000]})
            return {"answer": ans or ""}

    async def llm(node, msgs: list[dict]) -> str:
        with mlflow.start_span(name=f"flow.llm:{node.id}", span_type=SpanType.LLM) as sp:
            sp.set_inputs({"node": node.id, "model": node.model, "messages": msgs})
            if node.tools:
                log.info("flow node %s: tools %s not bound in chat turns (answering without tools)", node.id, node.tools)
            out = await call_llm(node.model, msgs)
            sp.set_outputs({"answer": out[:4000]})
            return out

    async def judge(q: str, text: str) -> bool:
        out = await call_llm(None, [{"role": "system", "content": JUDGE_SYS},
                                    {"role": "user", "content": f"{q}\n\n{text[:4000]}"}])
        return yes(out)

    async def no_tool(node, _text: str) -> str:
        raise FlowError(node.id, NOT_IN_CHAT["tool"])

    async def no_sql(node, _text: str) -> str:
        raise FlowError(node.id, NOT_IN_CHAT["sql"])

    async def no_approve(node, _text: str) -> bool:  # fail closed — the engine treats a missing callback as approved
        raise FlowError(node.id, NOT_IN_CHAT["approval"])

    done: dict[str, Any] = {"ok": False, "answer": "", "error": "흐름이 끝나지 않았습니다"}
    async for ev in run_flow(wf, question, call_agent=call_agent, call_tool=no_tool, judge=judge, approve=no_approve,
                             call_llm=llm, call_sql=no_sql):
        if events is not None:
            events.append({k: v for k, v in ev.items() if k != "state"})
        if ev.get("type") == "done":
            done = ev
    return done


def failure_text(done: dict, plan: PlacementPlan) -> str:
    node = done.get("node")
    name = next((n.get("name") for n in plan.workflow.get("nodes") or [] if n.get("id") == node), None) or node
    return f"흐름을 끝까지 돌리지 못했습니다{f' — {name} 단계' if name else ''}: {done.get('error') or '알 수 없는 오류'}"


async def stream_flow(plan: PlacementPlan, *, question: str, result, **kw) -> AsyncIterator[tuple[str, Any]]:
    """``run_flow_turn`` as native stream events (one AI message) — used inside the turn's root span."""
    from langchain_core.messages import AIMessage, AIMessageChunk

    events: list[dict] = []
    done = await run_flow_turn(plan, question=question, events=events, **kw)
    text = done.get("answer") if done.get("ok") else failure_text(done, plan)
    text = text or "(흐름이 빈 답을 냈습니다)"
    result.answer = text
    result.status = "completed" if done.get("ok") else "failed"
    span = mlflow.get_current_active_span()
    if span is not None:
        span.set_attributes({"flow.ok": bool(done.get("ok")), "flow.calls": int(done.get("calls") or 0),
                             "flow.nodes_done": sum(1 for e in events if e.get("type") == "node_done")})
    yield "messages", (AIMessageChunk(content=text, id="flow"), {})
    yield "updates", {"flow": {"messages": [AIMessage(content=text, id="flow")]}}
