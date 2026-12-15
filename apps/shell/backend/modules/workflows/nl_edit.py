"""말로 흐름 고치기 (T190J2) — 문장 → 그래프 변경 제안(ops) → 적용한 흐름 · 차이.

Pure functions (unit-tested): the route asks the project model (Unity AI Gateway, caller identity) for ``ops`` with
:func:`prompt`, falls back to :func:`rule_ops` (``○○ 는 △△ 에게 넘겨 줘``) when no model answers, then
:func:`apply_ops` builds the proposed flow and :func:`diff` the change list the canvas shows before 적용.
Nothing is saved here — 적용 = the designer's normal autosave of the returned flow.
"""

from __future__ import annotations

import copy
import json
import re
from typing import Any

KINDS = {"agent", "llm", "condition", "approval", "code", "tool", "transform"}
NODE_FIELDS = {"name", "when", "instructions", "input", "template", "message", "effort", "model", "code", "lang"}
EFFORTS = {"auto", "low", "medium", "high"}
MAX_OPS = 12

SYSTEM = """당신은 Agent Studio 흐름(그래프) 편집 도우미입니다. 사용자의 문장을 지금 흐름에 대한 변경 목록(ops)으로 바꿉니다.
JSON 하나만 답하세요: {"summary": "한 줄 요약(한국어)", "ops": [...]}
op 종류:
- {"op":"add_node","ref":"새1","kind":"agent|llm|condition|approval|code|tool|transform","name":"노드 이름",
   "after":"앞 노드 id","before":"뒤 노드 id(선택)","label":"앞에서 이 노드로 가는 갈래 이름(선택)",
   "target":"맡길 에이전트 ref(agent 일 때 — 아래 후보의 ref 만)","when":"언제 맡기나(agent)",
   "instructions":"지침(llm)","lang":"sql|set(code)","code":"SQL(code)","message":"보여 줄 내용(approval)"}
  · 갈래로 더하기(after 의 다른 갈래와 나란히) = "mode":"branch" (기본), 사이에 끼우기 = "mode":"insert"
- {"op":"connect","from":"id","to":"id","label":"갈래 이름(선택)"}
- {"op":"disconnect","from":"id","to":"id"}
- {"op":"remove_node","id":"노드 id"}
- {"op":"update_node","id":"노드 id","set":{"name"|"when"|"instructions"|"input"|"template"|"message"|"effort": 값}}
규칙: 지금 있는 노드 id 만 가리키고, 새 노드는 ref 로 가리킵니다. 시작(input) · 끝(output) 노드는 지우지 않습니다.
맡길 에이전트는 후보 목록에 있는 것만 씁니다 — 맞는 후보가 없으면 target 을 비우고 summary 에 그렇게 적습니다.
생각 깊이(effort)는 auto · low · medium · high 중 하나입니다. 변경이 필요 없으면 ops 를 비웁니다."""


def outline(wf: dict) -> str:
    """지금 흐름 — the model's view (ids · kinds · names · edges · members' when)."""
    lines = [f"부르는 방식: {wf.get('pattern', 'custom')}", "노드:"]
    for n in wf.get("nodes") or []:
        t = n.get("target") or {}
        extra = []
        if t.get("ref"):
            extra.append("대표(이 에이전트)" if t["ref"] == "self" else f"맡김={t.get('name') or t['ref']}")
        if n.get("when"):
            extra.append(f"언제={n['when'][:60]}")
        if n.get("disabled"):
            extra.append("꺼짐")
        lines.append(f"- {n['id']} [{n['kind']}] {n.get('name') or ''}" + (f" ({' · '.join(extra)})" if extra else ""))
    lines.append("연결:")
    for e in wf.get("edges") or []:
        lb = e.get("label") or ({"true": "맞음", "false": "아님"}.get(e.get("branch") or "", ""))
        lines.append(f"- {e['from']} → {e['to']}" + (f" ({lb})" if lb else ""))
    return "\n".join(lines)


def prompt(text: str, wf: dict, candidates: list[dict]) -> list[dict]:
    cands = "\n".join(f"- ref={c['ref']} · {c['name']}" + (f" · {str(c.get('description') or '')[:80]}" if c.get("description") else "")
                      for c in candidates[:20]) or "(없음)"
    user = f"지금 흐름:\n{outline(wf)}\n\n맡길 에이전트 후보:\n{cands}\n\n사용자 문장: {text}"
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": user}]


def parse_answer(raw: str) -> dict:
    """Model text → {"summary", "ops"} (first JSON object in the text; code fences allowed)."""
    t = (raw or "").strip()
    m = re.search(r"\{.*\}", t, re.S)
    if not m:
        raise ValueError("모델이 변경 목록을 돌려주지 않았습니다")
    d = json.loads(m.group(0))
    ops = d.get("ops") if isinstance(d, dict) else None
    if not isinstance(ops, list):
        raise ValueError("변경 목록(ops)이 없습니다")
    return {"summary": str(d.get("summary") or "")[:300], "ops": [o for o in ops if isinstance(o, dict)][:MAX_OPS]}


HANDOFF_RE = re.compile(r"^(?P<topic>.+?)\s*(?:은|는|이면|면)\s+(?P<who>.+?)\s*(?:에게|한테|으로|로)\s*(?:넘겨|맡겨|보내)")


def rule_ops(text: str, wf: dict, candidates: list[dict]) -> dict:
    """No model → the one sentence shape the mockup teaches: "환불 문의는 환불 에이전트에게 넘겨 줘"."""
    t = (text or "").strip()
    hit = next((c for c in sorted(candidates, key=lambda c: -len(c["name"])) if c["name"] and c["name"] in t), None)
    m = HANDOFF_RE.search(t)
    if not (hit or m):
        return {"summary": "", "ops": []}
    topic = (m.group("topic").strip() if m else "") or (hit["name"] if hit else "")
    who = hit["name"] if hit else m.group("who").strip()
    src = router_of(wf)
    op: dict[str, Any] = {"op": "add_node", "ref": "새1", "kind": "agent", "name": who, "after": src, "mode": "branch",
                          "label": topic[:40], "when": f"{topic} 이면"[:200]}
    if hit:
        op["target"] = hit["ref"]
    return {"summary": f"갈래 \"{topic}\" → \"{who}\" 에게 맡기기" + ("" if hit else " (맞는 에이전트가 없어 이름만 둡니다)"),
            "ops": [op]}


def router_of(wf: dict) -> str:
    """Where a new branch hangs: the lead (supervisor · ReAct), else the first 모델 호출 · 조건, else the start."""
    nodes = wf.get("nodes") or []
    for pick in (lambda n: n["id"] == "lead" or (n.get("target") or {}).get("ref") == "self",
                 lambda n: n["kind"] in ("llm", "condition"), lambda n: n["kind"] == "input"):
        n = next((x for x in nodes if pick(x)), None)
        if n:
            return n["id"]
    return nodes[0]["id"] if nodes else "start"


def _slug(base: str, taken: set[str], kind: str) -> str:
    b = re.sub(r"[^a-z0-9_]", "_", (base or "").lower()).strip("_")
    b = b if b and b[0].isalpha() else kind
    b = b[:30]
    for i in range(1, 200):
        nid = b if i == 1 and b not in taken else f"{b}_{i}"
        if nid not in taken:
            return nid
    raise ValueError("노드 이름표를 만들지 못했습니다")


def _free_spot(nodes: list[dict], x: float, y: float) -> tuple[float, float]:
    for dy in (0, 104, -104, 208, -208, 312, -312, 416):
        if not any(abs(((n.get("ui") or {}).get("x", 0)) - x) < 150 and abs(((n.get("ui") or {}).get("y", 0)) - (y + dy)) < 60
                   for n in nodes):
            return x, y + dy
    return x, y + 520


def apply_ops(wf: dict, ops: list[dict], candidates: list[dict]) -> tuple[dict, list[str]]:
    """Apply ops to a copy of the flow → (new flow, notes for ops that were skipped). Never raises on a bad op."""
    out = copy.deepcopy(wf)
    nodes: list[dict] = out.setdefault("nodes", [])
    edges: list[dict] = out.setdefault("edges", [])
    by_ref = {c["ref"]: c for c in candidates}
    alias: dict[str, str] = {}
    notes: list[str] = []
    ids = lambda: {n["id"] for n in nodes}  # noqa: E731
    end = next((n["id"] for n in nodes if n["kind"] == "output"), None)

    def rid(v: Any) -> str | None:
        v = str(v or "")
        v = alias.get(v, v)
        return v if v in ids() else None

    def has(a: str, b: str) -> bool:
        return any(e["from"] == a and e["to"] == b for e in edges)

    for o in ops[:MAX_OPS]:
        kind = o.get("op")
        if kind == "add_node":
            k = o.get("kind") if o.get("kind") in KINDS else "agent"
            name = str(o.get("name") or "")[:80]
            nid = _slug(name if re.search(r"[a-z]", name.lower()) else k, ids(), k)
            after = rid(o.get("after")) or router_of(out)
            before = rid(o.get("before"))
            a = next((n for n in nodes if n["id"] == after), None)
            ax, ay = ((a or {}).get("ui") or {}).get("x", 60), ((a or {}).get("ui") or {}).get("y", 200)
            x, y = _free_spot(nodes, ax + 240, ay)
            n: dict[str, Any] = {"id": nid, "kind": k, "name": name or nid, "ui": {"x": x, "y": y}}
            if k == "agent":
                c = by_ref.get(str(o.get("target") or ""))
                n["target"] = {"source": c["source"], "ref": c["ref"], "name": c["name"]} if c else \
                    {"source": "hub", "ref": "", "name": ""}
                n["input"] = "{{input}}"
                if not c and o.get("target"):
                    notes.append(f"\"{name}\": 후보에 없는 에이전트라 맡길 곳을 비워 둡니다 — 설정 판에서 고르세요")
                if o.get("when"):
                    n["when"] = str(o["when"])[:500]
            elif k == "llm":
                n |= {"input": "{{input}}", "instructions": str(o.get("instructions") or "")[:8000]}
                if o.get("effort") in EFFORTS and o["effort"] != "auto":
                    n["effort"] = o["effort"]
            elif k == "condition":
                n["condition"] = {"left": "{{input}}", "op": "contains", "right": str(o.get("right") or "")[:200]}
            elif k == "approval":
                n["message"] = str(o.get("message") or "{{input}}")[:2000]
            elif k == "code":
                lang = o.get("lang") if o.get("lang") in ("set", "sql") else "set"
                n |= {"lang": lang, "code": str(o.get("code") or "")[:8000] if lang == "sql" else "",
                      "template": "" if lang == "sql" else str(o.get("template") or "{{input}}")[:8000]}
            elif k == "tool":
                n |= {"tool": {"kind": "uc_function", "ref": str(o.get("tool") or "")}, "input": "{}"}
            elif k == "transform":
                n["template"] = str(o.get("template") or "{{input}}")[:8000]
            nodes.append(n)
            alias[str(o.get("ref") or nid)] = nid
            label = str(o.get("label") or "")[:80]
            if o.get("mode") == "insert":
                outs = [e for e in edges if e["from"] == after]
                edges[:] = [e for e in edges if e["from"] != after]
                edges.append({"from": after, "to": nid, **({"label": label} if label else {})})
                for e in outs:
                    if not has(nid, e["to"]):
                        edges.append({"from": nid, "to": e["to"]})
            else:
                edges.append({"from": after, "to": nid, **({"label": label} if label else {})})
                nxt = before or end
                if nxt and nxt != nid and not has(nid, nxt):
                    edges.append({"from": nid, "to": nxt})
        elif kind == "connect":
            a, b = rid(o.get("from")), rid(o.get("to"))
            if not a or not b or a == b:
                notes.append(f"잇기를 건너뜀 — 없는 노드 {o.get('from')} → {o.get('to')}")
                continue
            if not has(a, b):
                edges.append({"from": a, "to": b, **({"label": str(o['label'])[:80]} if o.get("label") else {})})
        elif kind == "disconnect":
            a, b = rid(o.get("from")), rid(o.get("to"))
            edges[:] = [e for e in edges if not (e["from"] == a and e["to"] == b)]
        elif kind == "remove_node":
            r = rid(o.get("id"))
            node = next((n for n in nodes if n["id"] == r), None)
            if node is None or node["kind"] in ("input", "output"):
                notes.append(f"지우기를 건너뜀 — {o.get('id')}")
                continue
            ins = [e for e in edges if e["to"] == r]
            outs = [e for e in edges if e["from"] == r]
            edges[:] = [e for e in edges if r not in (e["from"], e["to"])]
            for i in ins:  # keep the chain connected (same as the canvas' 지우기)
                for x in outs:
                    if not has(i["from"], x["to"]):
                        edges.append({"from": i["from"], "to": x["to"], **({"branch": i["branch"]} if i.get("branch") else {})})
            nodes[:] = [n for n in nodes if n["id"] != r]
            for n in nodes:
                if n.get("loop") and r in (n["loop"].get("body") or []):
                    n["loop"]["body"] = [b for b in n["loop"]["body"] if b != r]
        elif kind == "update_node":
            r = rid(o.get("id"))
            node = next((n for n in nodes if n["id"] == r), None)
            if node is None:
                notes.append(f"고치기를 건너뜀 — 없는 노드 {o.get('id')}")
                continue
            for f, v in (o.get("set") or {}).items():
                if f not in NODE_FIELDS:
                    continue
                if f == "effort" and (v not in EFFORTS or node["kind"] != "llm"):
                    if node["kind"] != "llm":
                        notes.append(f"{node.get('name') or r}: 생각 깊이는 모델 호출 노드에만 둡니다 — 대표 · 구성원의 모델 설정은 그 에이전트 구성 탭에서")
                    continue
                if f == "instructions" and node["kind"] != "llm":
                    continue
                node[f] = str(v)[:8000]
        else:
            notes.append(f"모르는 변경 {kind!r} 를 건너뜀")
    if out.get("pattern") not in ("react", "supervisor", "custom"):
        out["pattern"] = "custom"  # 부르는 방식 그래프를 고치면 '직접 그린 흐름' (디자이너와 같은 규칙)
    return out, notes


def diff(old: dict, new: dict) -> dict:
    """Change list for the proposal card + canvas marks (added · changed · removed)."""
    o = {n["id"]: n for n in old.get("nodes") or []}
    w = {n["id"]: n for n in new.get("nodes") or []}
    oe = {(e["from"], e["to"]): e for e in old.get("edges") or []}
    we = {(e["from"], e["to"]): e for e in new.get("edges") or []}
    keys = ("name", "when", "instructions", "input", "template", "message", "effort", "model", "code", "lang", "target")
    changed = []
    for i in o.keys() & w.keys():
        fs = [k for k in keys if (o[i].get(k) or None) != (w[i].get(k) or None)]
        if fs:
            changed.append({"id": i, "name": w[i].get("name") or i, "fields": fs})
    nm = lambda d, i: (d.get(i) or {}).get("name") or i  # noqa: E731
    return {
        "added_nodes": [{"id": i, "name": w[i].get("name") or i, "kind": w[i]["kind"]} for i in w if i not in o],
        "removed_nodes": [{"id": i, "name": o[i].get("name") or i, "kind": o[i]["kind"]} for i in o if i not in w],
        "changed_nodes": changed,
        "added_edges": [{"from": a, "to": b, "label": we[(a, b)].get("label") or "", "from_name": nm(w, a), "to_name": nm(w, b)}
                        for (a, b) in we if (a, b) not in oe],
        "removed_edges": [{"from": a, "to": b, "from_name": nm(o, a), "to_name": nm(o, b)} for (a, b) in oe if (a, b) not in we],
    }


def empty(d: dict) -> bool:
    return not any(d.values())
