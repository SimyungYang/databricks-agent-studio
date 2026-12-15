"""Pattern templates (docs/impl-workflows.md 3장) and the node catalog shown in the canvas palette."""

from __future__ import annotations

from typing import Any

NODE_KINDS: list[dict[str, Any]] = [
    {"kind": "llm", "label": "모델 호출", "group": "모델", "help": "지침과 과제 모델로 답하거나 다음에 갈 갈래를 고름"},
    {"kind": "code", "label": "코드 · 상태 쓰기", "group": "코드 (Python · SQL)", "help": "상태 칸에 값을 쓰거나 SQL · Python 을 돌림"},
    {"kind": "input", "label": "흐름 입력", "group": "흐름", "help": "사용자 질문 또는 배치 매개변수가 들어오는 곳"},
    {"kind": "output", "label": "최종 답", "group": "흐름", "help": "흐름의 마지막 답을 틀로 짜서 돌려줌"},
    {"kind": "agent", "label": "맡길 에이전트", "group": "에이전트", "help": "허브 · Genie · 코드 · 외부 에이전트에 일을 맡김"},
    {"kind": "tool", "label": "도구", "group": "도구", "help": "UC 함수 · MCP 도구 하나를 부름"},
    {"kind": "approval", "label": "사람 확인", "group": "사람 확인", "help": "사람이 승인해야 다음으로 넘어감"},
    {"kind": "condition", "label": "조건 분기", "group": "조건", "help": "값 비교 또는 모델 판정으로 갈래를 고름"},
    {"kind": "parallel", "label": "병렬", "group": "흐름 제어", "help": "뒤에 이은 노드를 동시에 돌림"},
    {"kind": "join", "label": "합치기", "group": "흐름 제어", "help": "앞 갈래 결과를 모아 다음으로 넘김"},
    {"kind": "loop", "label": "반복", "group": "흐름 제어", "help": "목록마다 또는 통과할 때까지(최대 횟수) 반복"},
    {"kind": "transform", "label": "입력 · 출력 변환", "group": "흐름 제어", "help": "앞 결과를 글 틀로 다시 짬"},
]

PATTERNS: list[dict[str, Any]] = [
    {"id": "supervisor", "label": "감독형", "summary": "대표 에이전트가 질문을 보고 맞는 하위 에이전트를 고릅니다",
     "modes": ["interactive"], "slots": 3},
    {"id": "sequential", "label": "순차 파이프라인", "summary": "앞 에이전트의 결과를 다음 에이전트가 이어받습니다",
     "modes": ["interactive", "batch"], "slots": 3},
    {"id": "parallel", "label": "병렬 후 합치기", "summary": "여러 에이전트가 동시에 일하고 결과를 하나로 묶습니다",
     "modes": ["interactive", "batch"], "slots": 3},
    {"id": "handoff", "label": "넘겨주기", "summary": "접수 판정 후 맡을 에이전트가 대화를 이어받습니다",
     "modes": ["interactive"], "slots": 2},
    {"id": "review_loop", "label": "검토 후 재작성", "summary": "작성 → 검토를 통과할 때까지(최대 횟수) 되풀이합니다",
     "modes": ["interactive", "batch"], "slots": 2},
]

X0, DX, DY = 60, 240, 120


def _n(nid: str, kind: str, name: str, x: float, y: float, **kw) -> dict:
    return {"id": nid, "kind": kind, "name": name, "ui": {"x": x, "y": y}, **kw}


def _agent(nid: str, name: str, x: float, y: float, target: dict | None, inp: str) -> dict:
    t = target or {"source": "hub", "ref": "", "name": ""}
    return _n(nid, "agent", name or t.get("name") or "에이전트", x, y, target=t, input=inp)


def build(pattern: str, targets: list[dict] | None = None) -> dict:
    """Skeleton for a pattern. ``targets`` fill the agent slots in order (missing → empty slot to pick later)."""
    tg = list(targets or [])

    def take(i: int) -> dict | None:
        return tg[i] if i < len(tg) else None

    y = 200
    if pattern == "supervisor":
        n = max(len(tg), 2)
        nodes = [_n("start", "input", "질문", X0, y)]
        nodes.append(_n("lead", "agent", "대표 에이전트", X0 + DX, y, target={"source": "hub", "ref": "self", "name": "이 에이전트"},
                        input="{{input}}"))
        for i in range(n):
            t = take(i)
            nodes.append(_agent(f"member_{i + 1}", (t or {}).get("name") or f"하위 에이전트 {i + 1}", X0 + 2 * DX,
                                y + (i - (n - 1) / 2) * DY, t, "{{input}}"))
        nodes.append(_n("finish", "output", "최종 답", X0 + 3 * DX, y, template="{{nodes.lead.output}}"))
        edges = [{"from": "start", "to": "lead"}, {"from": "lead", "to": "finish"}] + \
                [{"from": "lead", "to": f"member_{i + 1}"} for i in range(n)]
        return {"pattern": pattern, "nodes": nodes, "edges": edges, "run": {"mode": "interactive"}}
    if pattern == "sequential":
        n = max(len(tg), 3)
        nodes = [_n("start", "input", "입력", X0, y)]
        prev = "start"
        edges = []
        for i in range(n):
            nid = f"step_{i + 1}"
            inp = "{{input}}" if prev == "start" else f"{{{{nodes.{prev}.output}}}}"
            t = take(i)
            nodes.append(_agent(nid, (t or {}).get("name") or f"단계 {i + 1}", X0 + (i + 1) * DX, y, t, inp))
            edges.append({"from": prev, "to": nid})
            prev = nid
        nodes.append(_n("finish", "output", "최종 답", X0 + (n + 1) * DX, y, template=f"{{{{nodes.{prev}.output}}}}"))
        edges.append({"from": prev, "to": "finish"})
        return {"pattern": pattern, "nodes": nodes, "edges": edges, "run": {"mode": "interactive"}}
    if pattern == "parallel":
        n = max(len(tg), 3)
        nodes = [_n("start", "input", "입력", X0, y), _n("fan", "parallel", "동시에", X0 + DX, y)]
        edges = [{"from": "start", "to": "fan"}]
        for i in range(n):
            t = take(i)
            nid = f"branch_{i + 1}"
            nodes.append(_agent(nid, (t or {}).get("name") or f"갈래 {i + 1}", X0 + 2 * DX, y + (i - (n - 1) / 2) * DY, t,
                                "{{input}}"))
            edges += [{"from": "fan", "to": nid}, {"from": nid, "to": "merge"}]
        tmpl = "\n\n".join(f"[{i + 1}] {{{{nodes.branch_{i + 1}.output}}}}" for i in range(n))
        nodes.append(_n("merge", "join", "합치기", X0 + 3 * DX, y, join={"mode": "all_success"}, template=tmpl))
        nodes.append(_n("finish", "output", "최종 답", X0 + 4 * DX, y, template="{{nodes.merge.output}}"))
        edges.append({"from": "merge", "to": "finish"})
        return {"pattern": pattern, "nodes": nodes, "edges": edges, "run": {"mode": "interactive"}}
    if pattern == "handoff":
        a, b = take(0), take(1)
        nodes = [_n("start", "input", "질문", X0, y),
                 _n("triage", "condition", "맡을 곳 판정", X0 + DX, y,
                    condition={"left": "{{input}}", "op": "judge", "right": "",
                               "judge_prompt": f"이 질문은 '{(a or {}).get('name') or '첫 번째 에이전트'}' 가 맡을 일인가요?"}),
                 _agent("agent_a", (a or {}).get("name") or "에이전트 A", X0 + 2 * DX, y - DY / 2, a, "{{input}}"),
                 _agent("agent_b", (b or {}).get("name") or "에이전트 B", X0 + 2 * DX, y + DY / 2, b, "{{input}}"),
                 _n("finish", "output", "최종 답", X0 + 3 * DX, y,
                    template="{{nodes.agent_a.output}}{{nodes.agent_b.output}}")]
        edges = [{"from": "start", "to": "triage"}, {"from": "triage", "to": "agent_a", "branch": "true"},
                 {"from": "triage", "to": "agent_b", "branch": "false"}, {"from": "agent_a", "to": "finish"},
                 {"from": "agent_b", "to": "finish"}]
        return {"pattern": pattern, "nodes": nodes, "edges": edges, "run": {"mode": "interactive"}}
    if pattern == "review_loop":
        w, r = take(0), take(1)
        nodes = [_n("start", "input", "요청", X0, y),
                 _n("repeat", "loop", "통과할 때까지", X0 + DX, y,
                    loop={"mode": "until", "body": ["writer", "reviewer"], "max_iterations": 3,
                          "until": {"left": "{{nodes.reviewer.output}}", "op": "contains", "right": "통과"}}),
                 _agent("writer", (w or {}).get("name") or "작성 에이전트", X0 + 2 * DX, y - DY / 2, w,
                        "{{input}}\n\n검토 의견(있으면 반영): {{nodes.reviewer.output}}"),
                 _agent("reviewer", (r or {}).get("name") or "검토 에이전트", X0 + 2 * DX, y + DY / 2, r,
                        "다음 글을 검토하고, 충분하면 '통과'라고 답하세요.\n\n{{nodes.writer.output}}"),
                 _n("finish", "output", "최종 답", X0 + 3 * DX, y, template="{{nodes.writer.output}}")]
        edges = [{"from": "start", "to": "repeat"}, {"from": "repeat", "to": "finish"}]
        return {"pattern": pattern, "nodes": nodes, "edges": edges, "run": {"mode": "interactive"}}
    if pattern == "react":  # ReAct 기본형 — 모델 호출 하나가 도구를 골라 부르며 답함
        return {"pattern": "react", "nodes": [_n("start", "input", "질문", X0, y),
                                              _n("think", "llm", "모델 호출", X0 + DX, y, input="{{input}}",
                                                 instructions="도구로 확인한 값만 답합니다."),
                                              _n("finish", "output", "최종 답", X0 + 2 * DX, y, template="{{nodes.think.output}}")],
                "edges": [{"from": "start", "to": "think"}, {"from": "think", "to": "finish"}], "run": {"mode": "interactive"}}
    if pattern == "custom":
        return {"pattern": "custom", "nodes": [_n("start", "input", "입력", X0, y),
                                               _n("finish", "output", "최종 답", X0 + 2 * DX, y, template="{{input}}")],
                "edges": [{"from": "start", "to": "finish"}], "run": {"mode": "interactive"}}
    raise ValueError(f"unknown pattern {pattern}")


def supervisor_tools(wf: dict) -> list[dict]:
    """Supervisor pattern folded into Spec ``tools`` (the harness path that exists today: agents as tools)."""
    out = []
    for n in wf.get("nodes", []):
        t = n.get("target") or {}
        if n.get("kind") != "agent" or n.get("disabled") or t.get("ref") in ("", "self", None):
            continue
        desc = (n.get("when") or n.get("name") or t.get("name") or "")[:500]
        if t.get("source") == "genie":
            out.append({"kind": "genie_agent", "id": n["id"], "space_id": t["ref"].removeprefix("genie://"),
                        "description": desc or None})
        elif t.get("source") in ("hub", "code"):
            ref = t["ref"] if t["ref"].startswith("hub://") else f"hub://{t['ref']}"
            out.append({"kind": "a2a", "id": n["id"], "agent": ref, "description": desc or None})
        elif t.get("source") == "a2a":
            out.append({"kind": "a2a", "id": n["id"], "agent": t["ref"], "description": desc or None})
    return out
