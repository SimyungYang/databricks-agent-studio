"""구성원 · 부르는 방식 (T190J) — pure helpers between the members list and the flow graph.

Source of truth stays the agent's Spec draft: members are the flow's agent nodes (``spec.workflow``); for 감독형 they are
also folded into ``spec.tools`` (a2a · genie_agent — agents as tools, the harness path). Agent tools added elsewhere
(구성 탭 도구 추가 › 에이전트) show up here as members too, so one list covers both.
"""

from __future__ import annotations

import re
from typing import Any

from agent_spec.workflow import NODE_ID

PATTERN_IDS = ("supervisor", "handoff", "sequential", "parallel", "review_loop")
# 부르는 방식 5 (목업 MF_PATS) — 이름 · 그림 · 쉬운 설명
CALL_PATTERNS: list[dict[str, Any]] = [
    {"id": "supervisor", "label": "감독형", "pic": "대표 → A · B → 합침", "summary": "대표가 질문을 나눠 맡기고 결과를 합쳐 답",
     "modes": ["interactive"]},
    {"id": "handoff", "label": "에이전트로 넘기기", "pic": "분류 → A 가 대화를 맡음",
     "summary": "분류 후 맞는 에이전트에게 넘기고 그 에이전트가 대화를 맡음", "modes": ["interactive"]},
    {"id": "sequential", "label": "순차", "pic": "A → B → C", "summary": "정한 단계를 차례로 — 앞 결과를 다음에",
     "modes": ["interactive", "batch"]},
    {"id": "parallel", "label": "병렬 후 합치기", "pic": "A · B · C 동시 → 합침", "summary": "여러 관점을 동시에 돌려 결과를 합침",
     "modes": ["interactive", "batch"]},
    {"id": "review_loop", "label": "검토 후 고치기", "pic": "작성 → 검토 → 고침 반복", "summary": "작성 · 검토 판정 · 고침을 반복(상한 있음)",
     "modes": ["interactive", "batch"]},
]
SOURCE_LABEL = {"hub": "사내 에이전트", "code": "사내 에이전트 (코드)", "genie": "Genie 에이전트", "a2a": "외부 에이전트 (A2A)",
                "draft": "이 과제 초안"}
X0, DX, DY = 60, 250, 110


def rule_text(wf: dict | None) -> str:
    """오른쪽 위 '규칙' 한 줄 — the real limits of this flow (no invented numbers)."""
    if not wf:
        return "서브에이전트 없음 — 혼자 답함"
    p = wf.get("pattern")
    calls = ((wf.get("run") or {}).get("limits") or {}).get("max_node_calls", 30)
    if p == "supervisor":
        return f"대표가 '언제 맡기나'를 보고 고름 · 한 번에 부르는 횟수 최대 {calls}"
    if p == "handoff":
        return "분류가 한 곳으로 넘김 · 맞는 곳이 없으면 대표가 답함"
    if p == "sequential":
        return "정한 순서 · 앞 결과를 다음에 · 실패하면 멈춤"
    if p == "parallel":
        return "모두 동시에 · 결과 합치기"
    if p == "review_loop":
        loop = next((n for n in wf.get("nodes") or [] if n.get("kind") == "loop"), None)
        k = ((loop or {}).get("loop") or {}).get("max_iterations", 3)
        return f"검토 통과까지 최대 {k}번"
    steps = wf.get("max_steps", 25)
    nodes = [n for n in wf.get("nodes") or [] if n.get("kind") not in ("input", "output")]
    return f"그래프 흐름 — 노드 {len(nodes)} · 반복 최대 {steps}걸음"


def slug_id(base: str, taken: set[str], ref: str = "") -> str:
    s = re.sub(r"[^a-z0-9_]", "_", (base or "").lower()).strip("_")
    s = re.sub(r"_+", "_", s)
    if not s or len(s) < 3:  # 한글 이름 → 대상 id 앞부분 (hub://01a2… → a_01a2…, genie://01f1… → g_01f1…)
        tail = re.sub(r"[^a-z0-9]", "", ref.rsplit("/", 1)[-1].lower())[:10]
        s = f"{'g' if ref.startswith('genie://') else 'x' if ref.startswith('http') else 'a'}_{tail}" if tail else "member"
    s = s if re.match(r"^[a-z]", s) else f"m_{s}"
    s = s[:36]
    out, i = s, 2
    while out in taken or not re.match(NODE_ID, out):
        out = f"{s[:33]}_{i}"
        i += 1
    taken.add(out)
    return out


def _member_of_node(n: dict) -> dict:
    t = n.get("target") or {}
    return {"id": n["id"], "source": t.get("source") or "hub", "ref": t.get("ref") or "", "name": t.get("name") or n.get("name") or "",
            "when": n.get("when") or "", "on": not n.get("disabled", False), "origin": "flow"}


def _member_of_tool(t: dict) -> dict | None:
    if t.get("kind") == "genie_agent":
        return {"id": t["id"], "source": "genie", "ref": f"genie://{t.get('space_id')}", "name": t.get("description") or t["id"],
                "when": t.get("description") or "", "on": True, "origin": "tool"}
    if t.get("kind") == "a2a":
        ag = t.get("agent") or ""
        return {"id": t["id"], "source": "hub" if ag.startswith("hub://") else "a2a", "ref": ag,
                "name": t.get("description") or t["id"], "when": t.get("description") or "", "on": True, "origin": "tool"}
    return None


def members_of(spec: dict) -> list[dict]:
    """Members in order: the flow's agent nodes (not the lead) then agent tools not already in the flow."""
    wf = spec.get("workflow") or {}
    out = [_member_of_node(n) for n in wf.get("nodes") or []
           if n.get("kind") == "agent" and ((n.get("target") or {}).get("ref") or "") != "self"]
    have_ids = {m["id"] for m in out}
    have_refs = {m["ref"] for m in out if m["ref"]}
    for t in spec.get("tools") or []:
        m = _member_of_tool(t)
        if m and m["id"] not in have_ids and m["ref"] not in have_refs:
            out.append(m)
    return out


def _lead(x: float, y: float) -> dict:
    return {"id": "lead", "kind": "agent", "name": "대표 (이 에이전트)", "ui": {"x": x, "y": y},
            "target": {"source": "hub", "ref": "self", "name": "이 에이전트"}, "input": "{{input}}"}


def _agent(m: dict, x: float, y: float, inp: str) -> dict:
    n = {"id": m["id"], "kind": "agent", "name": (m.get("name") or m["id"])[:80], "ui": {"x": x, "y": y},
         "target": {"source": m.get("source") or "hub", "ref": m.get("ref") or "", "name": (m.get("name") or "")[:200]},
         "input": inp}
    if m.get("when"):
        n["when"] = m["when"][:500]
    if m.get("on") is False:
        n["disabled"] = True
    return n


def build(pattern: str, members: list[dict], *, base: dict | None = None) -> dict:
    """Members → flow graph for one 부르는 방식. ``base`` (the previous flow) keeps run · state · 반복 한도 and the
    node positions of nodes that keep their id."""
    ms = [m for m in members if m.get("ref")]
    y = 200
    n = len(ms)
    span = lambda i: y + (i - (n - 1) / 2) * DY  # noqa: E731
    nodes: list[dict]
    edges: list[dict]
    if pattern == "supervisor":
        nodes = [{"id": "start", "kind": "input", "name": "질문", "ui": {"x": X0, "y": y}}, _lead(X0 + DX, y)]
        # 구성원은 대표 아래 줄에 (대표 → 최종 답 줄과 겹치지 않게) — 대표의 도구로 접힘
        nodes += [_agent(m, X0 + DX + (i % 3) * (DX - 20), y + DY * (1 + i // 3), "{{input}}") for i, m in enumerate(ms)]
        nodes.append({"id": "finish", "kind": "output", "name": "최종 답", "ui": {"x": X0 + 3 * DX + 40, "y": y},
                      "template": "{{nodes.lead.output}}"})
        edges = [{"from": "start", "to": "lead"}, {"from": "lead", "to": "finish"}] + [{"from": "lead", "to": m["id"]} for m in ms]
    elif pattern == "handoff":
        nodes = [{"id": "start", "kind": "input", "name": "질문", "ui": {"x": X0, "y": y}},
                 {"id": "triage", "kind": "llm", "name": "분류 — 맡을 곳 고르기", "ui": {"x": X0 + DX, "y": y},
                  "instructions": "질문을 보고 어느 에이전트가 맡을지 고릅니다. 답은 짧게 질문의 요지만 적습니다.",
                  "input": "{{input}}"}]
        nodes += [_agent(m, X0 + 2 * DX, span(i), "{{input}}") for i, m in enumerate(ms)]
        nodes.append(_lead(X0 + 2 * DX, y + (n + 1) / 2 * DY))
        nodes[-1]["name"] = "대표 (맞는 곳이 없으면)"
        tmpl = "".join(f"{{{{nodes.{m['id']}.output}}}}" for m in ms) + "{{nodes.lead.output}}"
        nodes.append({"id": "finish", "kind": "output", "name": "최종 답", "ui": {"x": X0 + 3 * DX, "y": y}, "template": tmpl})
        edges = [{"from": "start", "to": "triage"}]
        edges += [{"from": "triage", "to": m["id"], "label": (m.get("when") or m.get("name") or m["id"])[:80]} for m in ms]
        edges += [{"from": "triage", "to": "lead", "label": "맞는 곳이 없으면"}]
        edges += [{"from": m["id"], "to": "finish"} for m in ms] + [{"from": "lead", "to": "finish"}]
    elif pattern == "sequential":
        nodes = [{"id": "start", "kind": "input", "name": "입력", "ui": {"x": X0, "y": y}}]
        edges = []
        prev = "start"
        for i, m in enumerate(ms):
            nodes.append(_agent(m, X0 + (i + 1) * DX, y, "{{input}}" if prev == "start" else f"{{{{nodes.{prev}.output}}}}"))
            edges.append({"from": prev, "to": m["id"]})
            prev = m["id"]
        nodes.append({"id": "finish", "kind": "output", "name": "최종 답", "ui": {"x": X0 + (n + 1) * DX, "y": y},
                      "template": f"{{{{nodes.{prev}.output}}}}" if prev != "start" else "{{input}}"})
        edges.append({"from": prev, "to": "finish"})
    elif pattern == "parallel":
        nodes = [{"id": "start", "kind": "input", "name": "입력", "ui": {"x": X0, "y": y}},
                 {"id": "fan", "kind": "parallel", "name": "동시에", "ui": {"x": X0 + DX, "y": y}}]
        nodes += [_agent(m, X0 + 2 * DX, span(i), "{{input}}") for i, m in enumerate(ms)]
        tmpl = "\n\n".join(f"[{m.get('name') or m['id']}]\n{{{{nodes.{m['id']}.output}}}}" for m in ms)
        nodes.append({"id": "merge", "kind": "join", "name": "합치기", "ui": {"x": X0 + 3 * DX, "y": y},
                      "join": {"mode": "all_success" if all(m.get("on", True) for m in ms) else "any_success"}, "template": tmpl})
        nodes.append({"id": "finish", "kind": "output", "name": "최종 답", "ui": {"x": X0 + 4 * DX, "y": y},
                      "template": "{{nodes.merge.output}}"})
        edges = [{"from": "start", "to": "fan"}] + [{"from": "fan", "to": m["id"]} for m in ms] + \
                [{"from": m["id"], "to": "merge"} for m in ms] + [{"from": "merge", "to": "finish"}]
    elif pattern == "review_loop":
        w = ms[0] if ms else None
        r = ms[1] if len(ms) > 1 else None
        writer = _agent(w, X0 + 2 * DX, y - DY / 2, "") if w else _lead(X0 + 2 * DX, y - DY / 2)
        reviewer = _agent(r, X0 + 2 * DX, y + DY / 2, "") if r else _lead(X0 + 2 * DX, y + DY / 2)
        if not r and not w:
            reviewer["id"] = "lead_review"
        elif not r:
            reviewer["id"] = "lead"
        writer["input"] = f"{{{{input}}}}\n\n검토 의견(있으면 반영): {{{{nodes.{reviewer['id']}.output}}}}"
        reviewer["input"] = f"다음 글을 검토하고, 충분하면 '통과'라고 답하세요.\n\n{{{{nodes.{writer['id']}.output}}}}"
        nodes = [{"id": "start", "kind": "input", "name": "요청", "ui": {"x": X0, "y": y}},
                 {"id": "repeat", "kind": "loop", "name": "통과할 때까지", "ui": {"x": X0 + DX, "y": y},
                  "loop": {"mode": "until", "body": [writer["id"], reviewer["id"]], "max_iterations": 3,
                           "until": {"left": f"{{{{nodes.{reviewer['id']}.output}}}}", "op": "contains", "right": "통과"}}},
                 writer, reviewer,
                 {"id": "finish", "kind": "output", "name": "최종 답", "ui": {"x": X0 + 3 * DX, "y": y},
                  "template": f"{{{{nodes.{writer['id']}.output}}}}"}]
        nodes += [_agent(m, X0 + 3 * DX, y + (i + 1) * DY, "{{input}}") | {"disabled": True} for i, m in enumerate(ms[2:])]
        edges = [{"from": "start", "to": "repeat"}, {"from": "repeat", "to": "finish"}]
        edges += [{"from": "start", "to": m["id"]} for m in ms[2:]]
    else:
        raise ValueError(f"unknown pattern {pattern}")
    out: dict[str, Any] = {"pattern": pattern, "nodes": nodes, "edges": edges, "run": {"mode": "interactive"}}
    if base:
        for k in ("run", "state", "max_steps"):
            if k in base:
                out[k] = base[k]
        if pattern in ("supervisor", "handoff") and (out["run"] or {}).get("mode") in ("batch", "both"):
            out["run"] = {**out["run"], "mode": "interactive"}  # 대화형 전용 방식
        pos = {nd["id"]: nd.get("ui") for nd in base.get("nodes") or [] if nd.get("ui")}
        for nd in nodes:
            if nd["id"] in pos:
                nd["ui"] = pos[nd["id"]]
    return out


def sync(base: dict, members: list[dict]) -> dict:
    """Designer-edited graph (or 같은 부르는 방식) + changed members list → only the changed members are added · removed ·
    updated; every other node and edge stays as the person drew it."""
    wf = {**base, "nodes": [dict(n) for n in base.get("nodes") or []], "edges": [dict(e) for e in base.get("edges") or []]}
    want = {m["id"]: m for m in members if m.get("ref")}
    cur = {n["id"]: n for n in wf["nodes"] if n.get("kind") == "agent" and ((n.get("target") or {}).get("ref")) != "self"}
    gone = [i for i in cur if i not in want]
    for g in gone:  # bridge: a → gone → b becomes a → b, and "{{nodes.gone.output}}" reads a's output
        ins = [e for e in wf["edges"] if e["to"] == g and e["from"] not in gone]
        outs = [e for e in wf["edges"] if e["from"] == g]
        for a in ins:
            for b in outs:
                if b["to"] != g and not any(e["from"] == a["from"] and e["to"] == b["to"] for e in wf["edges"]):
                    wf["edges"].append({k: v for k, v in a.items() if k != "to"} | {"to": b["to"]})
        if len(ins) == 1:
            src_n = next((n for n in wf["nodes"] if n["id"] == ins[0]["from"]), {})
            rep = "{{input}}" if src_n.get("kind") == "input" else f"{{{{nodes.{ins[0]['from']}.output}}}}"
            for n in wf["nodes"]:
                for k in ("input", "template"):
                    if isinstance(n.get(k), str):
                        n[k] = n[k].replace(f"{{{{nodes.{g}.output}}}}", rep)
    wf["nodes"] = [n for n in wf["nodes"] if n["id"] not in gone]
    wf["edges"] = [e for e in wf["edges"] if e["from"] not in gone and e["to"] not in gone]
    for n in wf["nodes"]:
        m = want.get(n["id"])
        if m is None or n.get("kind") != "agent":
            continue
        n["target"] = {"source": m.get("source") or "hub", "ref": m["ref"], "name": (m.get("name") or "")[:200]}
        n["name"] = (m.get("name") or n.get("name") or n["id"])[:80]
        if m.get("when"):
            n["when"] = m["when"][:500]
        else:
            n.pop("when", None)
        if m.get("on") is False:
            n["disabled"] = True
        else:
            n.pop("disabled", None)
    ids = {n["id"] for n in wf["nodes"]}
    by = {n["id"]: n for n in wf["nodes"]}
    src = next((n["id"] for n in wf["nodes"] if n["id"] in ("lead", "triage")), None) or \
        next((n["id"] for n in wf["nodes"] if n.get("kind") == "llm"), None) or \
        next((n["id"] for n in wf["nodes"] if n.get("kind") == "input"), None)
    end = next((n["id"] for n in wf["nodes"] if n.get("kind") == "output"), None)
    p = wf.get("pattern")
    added = [m for i, m in want.items() if i not in ids]
    for k, m in enumerate(added):
        sx = (by.get(src or "", {}).get("ui") or {}).get("x", X0)
        nd = _agent(m, sx + DX, 400 + k * 70, "{{input}}")
        wf["nodes"].append(nd)
        if p == "sequential" and end:  # insert before the final answer
            last = next((e for e in wf["edges"] if e["to"] == end), None)
            if last:
                wf["edges"].remove(last)
                nd["input"] = f"{{{{nodes.{last['from']}.output}}}}" if by.get(last["from"], {}).get("kind") != "input" else "{{input}}"
                wf["edges"] += [{"from": last["from"], "to": nd["id"]}, {"from": nd["id"], "to": end}]
                by[end]["template"] = f"{{{{nodes.{nd['id']}.output}}}}"
            continue
        if p == "parallel" and "fan" in by and "merge" in by:
            wf["edges"] += [{"from": "fan", "to": nd["id"]}, {"from": nd["id"], "to": "merge"}]
            by["merge"]["template"] = (by["merge"].get("template") or "") + f"\n\n[{m.get('name') or nd['id']}]\n{{{{nodes.{nd['id']}.output}}}}"
            continue
        if src:
            e = {"from": src, "to": nd["id"]}
            if by.get(src, {}).get("kind") == "llm":
                e["label"] = (m.get("when") or m.get("name") or nd["id"])[:80]
            wf["edges"].append(e)
        if end and p != "supervisor":
            wf["edges"].append({"from": nd["id"], "to": end})
            if p == "handoff":
                by[end]["template"] = (by[end].get("template") or "") + f"{{{{nodes.{nd['id']}.output}}}}"
    if p in ("review_loop",) and (gone or added):
        return build(p, members, base=base)
    # 목록 순서 = 노드 순서 (순차는 순서가 곧 흐름이라 그 순서로 다시 놓음)
    order = [m["id"] for m in members if m.get("ref")]
    kept = [i for i in order if i in cur]
    if p == "sequential" and kept != [i for i in cur if i in want]:
        return build(p, members, base=base)
    slots = [k for k, n in enumerate(wf["nodes"]) if n["id"] in want]
    ranked = sorted((wf["nodes"][k] for k in slots), key=lambda n: order.index(n["id"]))
    for k, n in zip(slots, ranked, strict=True):
        wf["nodes"][k] = n
    if p == "supervisor" and (gone or added) and "lead" in by:  # 구성원 줄을 대표 아래에 다시 놓음
        lx, ly = (by["lead"].get("ui") or {}).get("x", X0 + DX), (by["lead"].get("ui") or {}).get("y", 200)
        for i, n in enumerate(ranked):
            n["ui"] = {"x": lx + (i % 3) * (DX - 20), "y": ly + DY * (1 + i // 3)}
    return wf


def unfold_member_tools(spec: dict, member_ids: set[str], member_refs: set[str]) -> None:
    """Agent tools that are members now live in the flow — drop them from ``spec.tools`` before folding again
    (the supervisor fold puts the enabled ones back with the same ids)."""
    keep = []
    for t in spec.get("tools") or []:
        m = _member_of_tool(t)
        if m and (m["id"] in member_ids or m["ref"] in member_refs):
            continue
        keep.append(t)
    spec["tools"] = keep
