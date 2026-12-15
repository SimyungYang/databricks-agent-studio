"""Agent Spec ``spec.workflow`` — multi-agent flow (docs/impl-workflows.md 4장).

Self-contained (pydantic only) so it can move verbatim to ``packages/agent-spec/src/agent_spec/workflow.py``.
Structural checks (W01~W08) are in ``check()`` — never raise there; the canvas shows them as badges.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

NODE_ID = r"^[a-z][a-z0-9_]{0,39}$"
MAX_NODES = 60


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


NodeKind = Literal["input", "output", "agent", "tool", "approval", "condition", "parallel", "join", "loop", "transform",
                   "llm", "code"]  # llm = 모델 호출 (지침 + 과제 모델) · code = 상태 쓰기 / SQL / Python
Pattern = Literal["supervisor", "sequential", "parallel", "handoff", "review_loop", "custom", "react"]
STATE_KEY = r"^[a-z][a-z0-9_]{0,39}$"


class Pos(_M):
    x: float = 0
    y: float = 0


class Target(_M):
    """Who an agent node calls. hub = placed agent (hub://<id>), genie = Genie Agent (space id),
    code = code agent imported to the hub (hub://<id>, its own app), a2a = external agent card URL."""
    source: Literal["hub", "genie", "code", "a2a"] = "hub"
    ref: str = ""
    name: str = ""


class ToolRef(_M):
    kind: Literal["uc_function", "mcp_service"] = "uc_function"
    ref: str = ""  # catalog.schema.function | system.ai.<mcp> / c.s.<mcp>
    tool_name: str | None = None  # mcp_service: one allowed tool


class Output(_M):
    format: Literal["text", "json"] = "text"
    path: str | None = None  # json: dotted path to keep (e.g. "items.0.title")


class Condition(_M):
    left: str = ""
    op: Literal["eq", "ne", "gt", "ge", "lt", "le", "contains", "judge"] = "eq"
    right: str = ""
    judge_prompt: str | None = None  # op=judge: yes/no question answered by the project model


class Join(_M):
    mode: Literal["all_success", "any_success", "all_done"] = "all_success"


class Loop(_M):
    mode: Literal["for_each", "until"] = "for_each"
    items: str = ""  # for_each: template that renders a JSON list
    body: list[str] = []  # node ids repeated (chain)
    until: Condition | None = None  # until: stop when true
    max_iterations: Annotated[int, Field(ge=1, le=10)] = 3
    concurrency: Annotated[int, Field(ge=1, le=10)] = 1


class Node(_M):
    id: Annotated[str, Field(pattern=NODE_ID)]
    kind: NodeKind
    name: Annotated[str, Field(max_length=80)] = ""
    disabled: bool = False
    ui: Pos = Pos()
    # agent · tool
    target: Target | None = None
    tool: ToolRef | None = None
    input: Annotated[str, Field(max_length=8000)] = ""  # 넘길 입력 (template); tool = args JSON template
    output: Output = Output()
    on_error: Literal["fail", "continue", "retry"] = "fail"
    retries: Annotated[int, Field(ge=0, le=3)] = 0
    timeout_s: Annotated[int, Field(ge=10, le=7200)] = 600
    approval: bool = False  # 승인 필요 — ask a person before the call
    # approval
    approvers: list[str] = []
    message: Annotated[str, Field(max_length=2000)] = ""
    task: Literal["approve", "input", "choose"] = "approve"  # 사람 확인: 승인 · 반려 / 답 입력 / 고르기 (배치 태스크와 같은 뜻)
    choices: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=20)] = []
    # condition · join · loop · transform · output
    condition: Condition | None = None
    join: Join | None = None
    loop: Loop | None = None
    template: Annotated[str, Field(max_length=8000)] = ""
    # 구성원 · 그래프 디자이너 (T190J) — 모두 기본값이면 예전 흐름과 같은 뜻
    when: Annotated[str, Field(max_length=500)] = ""  # agent: 언제 맡기나 (감독형 도구 설명 · 넘기기 판정)
    instructions: Annotated[str, Field(max_length=8000)] = ""  # llm: 지침
    model: str | None = None  # llm: 모델 서비스 (None = 과제 기본 모델)
    tools: Annotated[list[str], Field(max_length=20)] = []  # llm: 이 노드에서 고를 수 있는 도구 (UC 함수 이름)
    lang: Literal["set", "sql", "python"] = "set"  # code: 상태 쓰기(틀) · SQL(사용자 권한) · Python(배치 · 코드만)
    code: Annotated[str, Field(max_length=8000)] = ""  # code: SQL / Python 본문 (set 은 template)
    save_as: Annotated[str, Field(pattern=STATE_KEY)] | None = None  # 이 노드 결과를 쓸 상태 칸
    effort: Literal["auto", "low", "medium", "high"] = "auto"  # llm: 생각 깊이 (auto = 모델 기본, T190J2)
    skills: Annotated[list[Annotated[str, Field(pattern=r"^[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_-]+$")]], Field(max_length=5)] = []
    # llm: 따를 스킬 (UC 스킬 이름 c.s.name) — 부를 때 SKILL.md 를 읽어 지침 앞에 둠 (사본 없음)


class Edge(_M):
    from_: Annotated[str, Field(alias="from")]
    to: str
    branch: str | None = None  # after a condition: "true" | "false"
    label: Annotated[str, Field(max_length=80)] = ""  # 조건 연결선 이름 — 모델 호출 노드 뒤 갈래면 모델이 이 이름으로 고름

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Param(_M):
    name: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
    default: str = ""
    description: str = ""


class Schedule(_M):
    cron: str  # Quartz (Jobs) — e.g. "0 0 9 ? * MON-FRI"
    timezone: str = "Asia/Seoul"
    paused: bool = False


class Trigger(_M):
    kind: Literal["none", "file_arrival", "table_update"] = "none"
    url: str | None = None  # file_arrival: /Volumes/... path
    tables: list[str] = []  # table_update: catalog.schema.table


class RunAs(_M):
    kind: Literal["owner", "service_principal"] = "owner"
    application_id: str | None = None


class Notifications(_M):
    on_start: list[str] = []
    on_success: list[str] = []
    on_failure: list[str] = []
    on_approval: list[str] = []


class Limits(_M):
    timeout_s: Annotated[int, Field(ge=60, le=172800)] = 3600
    max_concurrent_runs: Annotated[int, Field(ge=1, le=100)] = 1
    budget_policy_id: str | None = None  # serverless budget policy (cost attribution · limits)
    max_node_calls: Annotated[int, Field(ge=1, le=200)] = 30  # interactive: agent+tool calls per turn


class RunConfig(_M):
    mode: Literal["interactive", "batch", "both"] = "interactive"
    schedule: Schedule | None = None
    trigger: Trigger = Trigger()
    parameters: list[Param] = []
    run_as: RunAs = RunAs()
    notifications: Notifications = Notifications()
    limits: Limits = Limits()


class StateField(_M):
    """상태 모양 — 노드 사이에 들고 다니는 칸 (LangGraph State 의 키)."""
    name: Annotated[str, Field(pattern=STATE_KEY)]
    type: Literal["text", "number", "list", "json"] = "text"
    reducer: Literal["replace", "append"] = "replace"  # append = 목록에 덧붙임 (LangGraph operator.add)
    description: Annotated[str, Field(max_length=200)] = ""


class Workflow(_M):
    pattern: Pattern = "custom"
    nodes: Annotated[list[Node], Field(max_length=MAX_NODES)] = []
    edges: list[Edge] = []
    run: RunConfig = RunConfig()
    state: Annotated[list[StateField], Field(max_length=30)] = []
    max_steps: Annotated[int, Field(ge=1, le=100)] = 25  # 반복 한도 — 한 번 실행에서 노드를 도는 최대 걸음 (LangGraph recursion_limit)

    def node(self, nid: str) -> Node | None:
        return next((n for n in self.nodes if n.id == nid), None)

    def dump(self) -> dict[str, Any]:
        """JSON form. Fields added for the designer are left out while they hold their defaults, so flows made
        before them keep the same bytes (and the agent's spec hash)."""
        return strip_new_defaults(self.model_dump(mode="json", by_alias=True))


def strip_new_defaults(d: dict[str, Any]) -> dict[str, Any]:
    """Drop designer-era fields that still hold their defaults (in place) — older flows keep their bytes · hash, and
    Jobs built from an older agent_spec still accept flows that do not use the new fields."""
    for n in d.get("nodes") or []:
        for k, v in NODE_NEW_DEFAULTS.items():
            if n.get(k) == v:
                n.pop(k, None)
    for e in d.get("edges") or []:
        if e.get("label") == "":
            e.pop("label")
    for k, v in FLOW_NEW_DEFAULTS.items():
        if d.get(k) == v:
            d.pop(k)
    return d


NODE_NEW_DEFAULTS: dict[str, Any] = {"task": "approve", "choices": [], "when": "", "instructions": "", "model": None, "tools": [], "lang": "set", "code": "",
                                     "save_as": None, "effort": "auto",
                                     "skills": []}
FLOW_NEW_DEFAULTS: dict[str, Any] = {"state": [], "max_steps": 25}


# ── structural checks ─────────────────────────────────────────────────────────────────────────────
REF_RE = re.compile(r"\{\{\s*nodes\.([a-z][a-z0-9_]*)\.output\s*\}\}")
STATE_RE = re.compile(r"\{\{\s*state\.([a-z][a-z0-9_]*)\s*\}\}")


def refs_in(text: str) -> set[str]:
    return set(REF_RE.findall(text or ""))


def state_refs_in(text: str) -> set[str]:
    return set(STATE_RE.findall(text or ""))


def has_cycle(wf: "Workflow") -> bool:
    on = [n.id for n in wf.nodes if not n.disabled]
    return topo_order(on, effective_edges(wf)) is None


def router_edges(wf: "Workflow", nid: str) -> list[tuple[str, str]]:
    """Outgoing (target, label) of a 모델 호출 node that has more than one way out — the model picks one label."""
    n = wf.node(nid)
    if n is None or n.kind != "llm":
        return []
    outs = [e for e in wf.edges if e.from_ == nid]
    return [(e.to, e.label) for e in outs] if len(outs) > 1 else []


def issue(rule: str, message: str, node: str | None = None, level: str = "error") -> dict:
    return {"rule": rule, "message": message, "node": node, "level": level}


def effective_edges(wf: Workflow) -> list[tuple[str, str, str | None]]:
    """Edges with disabled nodes bypassed (a → off → b becomes a → b; branch of the first hop kept)."""
    off = {n.id for n in wf.nodes if n.disabled}
    outs: dict[str, list[tuple[str, str | None]]] = {}
    for e in wf.edges:
        outs.setdefault(e.from_, []).append((e.to, e.branch))
    res: list[tuple[str, str, str | None]] = []
    for e in wf.edges:
        if e.from_ in off:
            continue
        stack, seen = [(e.to, e.branch)], set()
        while stack:
            to, br = stack.pop()
            if to in seen:
                continue
            seen.add(to)
            if to in off:
                stack.extend((t, br) for t, _ in outs.get(to, []))
            else:
                res.append((e.from_, to, br))
    return list(dict.fromkeys(res))


def topo_order(ids: list[str], edges: list[tuple[str, str, str | None]]) -> list[str] | None:
    indeg = {i: 0 for i in ids}
    for a, b, _ in edges:
        if a in indeg and b in indeg:
            indeg[b] += 1
    queue = [i for i in ids if indeg[i] == 0]
    out = []
    while queue:
        n = queue.pop(0)
        out.append(n)
        for a, b, _ in edges:
            if a == n and b in indeg:
                indeg[b] -= 1
                if indeg[b] == 0:
                    queue.append(b)
    return out if len(out) == len(ids) else None


def check(wf: Workflow) -> list[dict]:
    out: list[dict] = []
    ids = [n.id for n in wf.nodes]
    dup = {i for i in ids if ids.count(i) > 1}
    for i in sorted(dup):
        out.append(issue("W01", f"노드 이름표 {i} 가 겹칩니다", i))
    known = set(ids)
    for e in wf.edges:
        if e.from_ not in known or e.to not in known:
            out.append(issue("W01", f"없는 노드를 잇는 연결이 있습니다 ({e.from_} → {e.to})"))
    if out:
        return out
    on = [n for n in wf.nodes if not n.disabled]
    on_ids = [n.id for n in on]
    edges = effective_edges(wf)
    order = topo_order(on_ids, edges)
    batch = wf.run.mode in ("batch", "both")
    if order is None:
        if batch:
            out.append(issue("W02", "연결이 고리를 이룹니다 — 예약 · 배치는 되돌아가는 연결 대신 반복 노드로 만드세요"))
        else:
            out.append(issue("W02", f"되돌아가는 연결이 있습니다 — 한 번 실행에 최대 {wf.max_steps}걸음(반복 한도)까지 돕니다",
                             level="warn"))
    inputs = [n for n in on if n.kind == "input"]
    outputs = [n for n in on if n.kind == "output"]
    if wf.pattern != "supervisor":
        if len(inputs) != 1:
            out.append(issue("W03", "흐름 입력 노드가 정확히 1개 있어야 합니다"))
        if len(outputs) != 1:
            out.append(issue("W03", "최종 답 노드가 정확히 1개 있어야 합니다"))
    body_ids = {b for n in on if n.kind == "loop" and n.loop for b in n.loop.body}
    if len(inputs) == 1:
        reach, stack = set(), [inputs[0].id]
        while stack:
            cur = stack.pop()
            if cur in reach:
                continue
            reach.add(cur)
            stack.extend(b for a, b, _ in edges if a == cur)
            node = wf.node(cur)
            if node and node.kind == "loop" and node.loop:
                stack.extend(node.loop.body)
        for n in on:
            if n.id not in reach:
                out.append(issue("W03", f"{n.name or n.id}: 흐름 입력에서 닿지 않습니다", n.id))
    for n in on:
        nexts = [(b, br) for a, b, br in edges if a == n.id]
        if n.kind == "condition":
            if not n.condition or not n.condition.left.strip():
                out.append(issue("W08", f"{n.name or n.id}: 비교할 값이 비어 있습니다", n.id))
            if n.condition and n.condition.op == "judge" and not (n.condition.judge_prompt or "").strip():
                out.append(issue("W08", f"{n.name or n.id}: 모델 판정 질문이 비어 있습니다", n.id))
            branches = {br for _, br in nexts}
            if nexts and not branches <= {"true", "false"}:
                out.append(issue("W04", f"{n.name or n.id}: 조건 뒤 연결은 '맞음' · '아님' 갈래여야 합니다", n.id))
            if nexts and "true" not in branches and "false" not in branches:
                out.append(issue("W04", f"{n.name or n.id}: 갈래가 없습니다", n.id))
        if n.kind == "llm":
            outs = [e for e in wf.edges if e.from_ == n.id]
            if len(outs) > 1 and any(not e.label.strip() for e in outs):
                out.append(issue("W04", f"{n.name or n.id}: 갈래가 여럿이면 연결선마다 이름을 적으세요 — 모델이 이름으로 고릅니다",
                                 n.id))
            if len(outs) > 1 and batch:
                out.append(issue("W05", f"{n.name or n.id}: 모델이 고르는 갈래는 대화형에서만 돕니다 — 예약 · 배치는 조건 분기 "
                                        "노드를 쓰세요", n.id))
        if n.kind == "code":
            if n.lang == "set" and not n.template.strip():
                out.append(issue("W08", f"{n.name or n.id}: 상태에 쓸 값을 적으세요", n.id))
            if n.lang == "set" and not n.save_as:
                out.append(issue("W08", f"{n.name or n.id}: 값을 쓸 상태 칸을 고르세요", n.id))
            if n.lang in ("sql", "python") and not n.code.strip():
                out.append(issue("W08", f"{n.name or n.id}: 코드를 적으세요", n.id))
            if n.lang == "python" and wf.run.mode in ("interactive", "both"):
                out.append(issue("W08", f"{n.name or n.id}: Python 코드는 예약 · 배치 실행과 내보낸 코드에서만 돕니다 — "
                                        "미리보기는 건너뜁니다", n.id, "warn"))
        state_names = {f.name for f in wf.state}
        if n.save_as and n.save_as not in state_names:
            out.append(issue("W08", f"{n.name or n.id}: 상태 칸 {n.save_as} 가 상태 모양에 없습니다", n.id))
        for sr in state_refs_in(n.input) | state_refs_in(n.template) | state_refs_in(n.message) | \
                state_refs_in(n.instructions) | state_refs_in(n.code) | state_refs_in(n.condition.left if n.condition else ""):
            if sr not in state_names:
                out.append(issue("W08", f"{n.name or n.id}: 상태 칸 {sr} 가 상태 모양에 없습니다", n.id))
        if n.kind == "agent" and (not n.target or not n.target.ref):
            out.append(issue("W08", f"{n.name or n.id}: 맡길 에이전트를 고르세요", n.id))
        if n.kind == "tool" and (not n.tool or not n.tool.ref):
            out.append(issue("W08", f"{n.name or n.id}: 부를 도구를 고르세요", n.id))
        if n.kind == "loop":
            lp = n.loop
            if not lp or not lp.body:
                out.append(issue("W08", f"{n.name or n.id}: 반복할 노드를 고르세요", n.id))
            elif lp.mode == "for_each":
                if len(lp.body) != 1:
                    out.append(issue("W06", f"{n.name or n.id}: 목록 반복의 몸체는 노드 1개여야 합니다", n.id))
                if not lp.items.strip():
                    out.append(issue("W08", f"{n.name or n.id}: 반복할 목록을 정하세요", n.id))
            elif lp.mode == "until" and (not lp.until or not lp.until.left.strip()):
                out.append(issue("W08", f"{n.name or n.id}: 멈출 조건을 정하세요", n.id))
            for b in (lp.body if lp else []):
                if b not in known:
                    out.append(issue("W01", f"{n.name or n.id}: 없는 노드 {b} 를 반복합니다", n.id))
        upstream = ancestors(n.id, edges, wf)
        for r in refs_in(n.input) | refs_in(n.template) | refs_in(n.message) | \
                refs_in(n.condition.left if n.condition else "") | refs_in(n.loop.items if n.loop else ""):
            if r not in known:
                out.append(issue("W08", f"{n.name or n.id}: 없는 노드 {r} 의 출력을 씁니다", n.id))
            elif r not in upstream and r != n.id and n.id not in body_ids:
                out.append(issue("W08", f"{n.name or n.id}: {r} 는 이 노드보다 먼저 돌지 않습니다", n.id, "warn"))
    mode = wf.run.mode
    if mode in ("batch", "both"):
        if wf.pattern == "supervisor":
            out.append(issue("W05", "감독형은 대화형으로만 돕니다 — 배치는 순차 · 병렬 흐름으로 바꾸세요"))
        if wf.pattern == "handoff":
            out.append(issue("W05", "넘겨주기는 배치에서 판정 후 갈래로만 돕니다 (대화 이어받기 없음)", level="warn"))
        for n in on:
            if n.kind == "agent" and n.target and n.target.source != "genie":
                out.append(issue("W09", f"{n.name or n.id}: {batch_agent_reason(n.target.source, n.target.ref)}", n.id))
        if any(n.kind == "approval" or n.approval for n in on):
            out.append(issue("W07", "배치의 사람 승인은 작업함에서 기다립니다 — 시간 제한이 지나면 실패로 끝납니다",
                             level="warn"))
    if mode == "interactive" and wf.run.schedule:
        out.append(issue("W05", "일정은 배치 실행에서만 씁니다", level="warn"))
    return out


BATCH_AGENT_RULE = ("예약 · 배치 실행은 실행한 사람의 권한을 대신 쓸 수 없어 사내 게시 에이전트를 부르지 못합니다 — "
                    "지금은 Genie · UC 함수 · 모델 호출 · 코드 노드만 돕니다")


def batch_agent_reason(source: str, ref: str = "") -> str:
    """W09 — why an agent node cannot run in a scheduled · batch Job (lead decision 12-16: no flow-run SP yet)."""
    if ref == "self":
        return "대표(이 에이전트)는 예약 · 배치에서 부를 수 없습니다 — " + BATCH_AGENT_RULE.split(" — ")[1]
    if source == "a2a":
        return "외부 A2A 에이전트는 예약 · 배치에서 아직 부를 수 없습니다 — " + BATCH_AGENT_RULE.split(" — ")[1]
    return BATCH_AGENT_RULE


def ancestors(nid: str, edges: list[tuple[str, str, str | None]], wf: Workflow) -> set[str]:
    seen: set[str] = set()
    stack = [a for a, b, _ in edges if b == nid]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        stack.extend(a for a, b, _ in edges if b == cur)
    for n in wf.nodes:  # loop bodies run "inside" their loop node → see the loop's ancestors
        if n.kind == "loop" and n.loop and nid in n.loop.body:
            seen |= ancestors(n.id, edges, wf) | {n.id}
            body = n.loop.body
            seen |= set(body[: body.index(nid)])
    return seen


def errors_of(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i["level"] == "error"]
