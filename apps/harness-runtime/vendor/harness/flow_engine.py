"""Flow executor (pure, async) — the same engine as the shell preview (트랙 J ``backend/modules/workflows/engine.py``).

Moved here so the harness runtime runs published flows (순차 · 병렬 후 합치기 · 넘기기 · 검토 후 고치기 · 그래프) in a
hub chat — T190D2. Every side effect is a callback (see ``harness.flow_runtime``). Keep the body identical to the shell
copy (``test_flow_engine_same_as_shell``) until the shell imports this module.
  call_agent(node, text) → {"answer", "trace_id"?}      call_tool(node, args_text) → str
  judge(question, text) → bool                           approve(node, text) → bool
Yields events: node_start · node_done · node_skip · node_error · done (answer).
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from agent_spec.workflow import Condition, Node, Workflow, effective_edges, has_cycle

CallAgent = Callable[[Node, str], Awaitable[dict]]
CallTool = Callable[[Node, str], Awaitable[str]]
Judge = Callable[[str, str], Awaitable[bool]]
Approve = Callable[[Node, str], Awaitable[bool]]
CallLLM = Callable[[Node, list[dict]], Awaitable[str]]  # 모델 호출 — messages → answer (project model, caller identity)
CallSQL = Callable[..., Awaitable[str]]  # 코드(SQL) (node, sql[, params]) — caller identity, UC governs; :input 은 묶은 값

TPL = re.compile(r"\{\{\s*([a-z_]+)(?:\.([a-z0-9_]+))?(?:\.([a-z0-9_]+))?\s*\}\}")


SQL_INPUT = re.compile(r"(?<![:\w]):input\b")


class FlowError(Exception):
    def __init__(self, node: str | None, message: str) -> None:
        super().__init__(message)
        self.node = node


def render(text: str, *, inp: str, outputs: dict[str, str], params: dict[str, str], item: str | None = None,
           round_: int | None = None, state: dict[str, Any] | None = None) -> str:
    def sub(m: re.Match) -> str:
        a, b, c = m.group(1), m.group(2), m.group(3)
        if a == "input" and b is None:
            return inp
        if a == "state" and b and c is None and state is not None:
            v = state.get(b, "")
            return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
        if a == "item" and b is None:
            return item or ""
        if a == "params" and b:
            return params.get(b, "")
        if a == "nodes" and b and c == "output":
            return outputs.get(b, "")
        if a == "loop" and b == "round":
            return str(round_ or 0)
        return m.group(0)
    return TPL.sub(sub, text or "")


def _num(v: str) -> float | None:
    try:
        return float(str(v).strip().replace(",", ""))
    except ValueError:
        return None


async def evaluate(cond: Condition, ctx: dict, judge: Judge | None) -> bool:
    left = render(cond.left, **ctx).strip()
    right = render(cond.right, **ctx).strip()
    if cond.op == "judge":
        if judge is None:
            raise FlowError(None, "모델 판정을 쓸 수 없습니다")
        return await judge(render(cond.judge_prompt or "", **ctx), left)
    if cond.op == "contains":
        return right.lower() in left.lower()
    if cond.op in ("eq", "ne"):
        ln, rn = _num(left), _num(right)
        same = (ln == rn) if ln is not None and rn is not None else left == right
        return same if cond.op == "eq" else not same
    ln, rn = _num(left), _num(right)
    if ln is None or rn is None:
        raise FlowError(None, f"숫자 비교에 숫자가 아닌 값이 있습니다 ({left[:30]} · {right[:30]})")
    return {"gt": ln > rn, "ge": ln >= rn, "lt": ln < rn, "le": ln <= rn}[cond.op]


def shape_output(node: Node, text: str) -> str:
    if node.output.format != "json" or not node.output.path:
        return text
    try:
        cur: Any = json.loads(text)
        for part in node.output.path.split("."):
            cur = cur[int(part)] if isinstance(cur, list) else cur[part]
        return cur if isinstance(cur, str) else json.dumps(cur, ensure_ascii=False)
    except (ValueError, KeyError, IndexError, TypeError):
        return text


ROUTE_SYS = "다음 갈래 이름 중 하나를 골라 그 이름만 그대로 답하세요. 다른 말은 쓰지 마세요."


def pick_label(answer: str, labels: list[str]) -> int:
    """Model's routing answer → edge index (exact, then contains either way; -1 = none)."""
    a = (answer or "").strip().strip("'\"「」").lower()
    for i, lb in enumerate(labels):
        if a == lb.strip().lower():
            return i
    for i, lb in enumerate(labels):
        lb_ = lb.strip().lower()
        if lb_ and (lb_ in a or (a and a in lb_)):
            return i
    return -1


def initial_state(wf: Workflow) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in wf.state:
        out[f.name] = [] if f.reducer == "append" or f.type == "list" else ("" if f.type != "number" else 0)
    return out


def write_state(wf: Workflow, state: dict[str, Any], key: str | None, value: str) -> None:
    if not key:
        return
    f = next((x for x in wf.state if x.name == key), None)
    v: Any = value
    if f is not None and f.type in ("json", "list"):
        try:
            v = json.loads(value)
        except ValueError:
            v = value
    elif f is not None and f.type == "number":
        v = _num(value) if _num(value) is not None else value
    if f is not None and f.reducer == "append":
        cur = state.get(key)
        cur = cur if isinstance(cur, list) else []
        state[key] = cur + (v if isinstance(v, list) else [v])
    else:
        state[key] = v


async def run_flow(wf: Workflow, user_input: str, *, call_agent: CallAgent, call_tool: CallTool | None = None,
                   judge: Judge | None = None, approve: Approve | None = None,
                   params: dict[str, str] | None = None, call_llm: CallLLM | None = None,
                   call_sql: CallSQL | None = None) -> AsyncIterator[dict]:
    """Runs the flow. DAG flows run in waves (parallel branches together); flows with a way back (ReAct-style
    graphs) run in steps like LangGraph super-steps, capped by ``wf.max_steps`` (반복 한도)."""
    params = {p.name: p.default for p in wf.run.parameters} | (params or {})
    edges = effective_edges(wf)
    on = {n.id: n for n in wf.nodes if not n.disabled}
    body = {b for n in on.values() if n.kind == "loop" and n.loop for b in n.loop.body}
    members = set()
    if wf.pattern == "supervisor":  # members are the lead's tools — not scheduled on their own
        members = {n.id for n in on.values() if n.kind == "agent" and n.target and n.target.ref != "self"}
    sched = [nid for nid in on if nid not in body and nid not in members]
    preds: dict[str, list[tuple[str, str | None]]] = {nid: [] for nid in sched}
    for a, b, br in edges:
        if b in preds and a in on and a not in members:
            preds[b].append((a, br))
    labels: dict[tuple[str, str], str] = {(e.from_, e.to): e.label for e in wf.edges}
    outputs: dict[str, str] = {}
    st: dict[str, Any] = initial_state(wf)
    status: dict[str, str] = {}  # ok · error · skipped
    branch_taken: dict[str, str] = {}  # condition → "true"/"false" · router → chosen target id
    calls = {"n": 0}
    limit = wf.run.limits.max_node_calls
    t_flow = time.monotonic()

    def ctx(item: str | None = None, round_: int | None = None) -> dict:
        return {"inp": user_input, "outputs": outputs, "params": params, "item": item, "round_": round_, "state": st}

    def count_call(n: Node) -> None:
        calls["n"] += 1
        if calls["n"] > limit:
            raise FlowError(n.id, f"한 번에 부를 수 있는 횟수({limit})를 넘었습니다")

    async def work(n: Node, item: str | None = None, round_: int | None = None) -> dict:
        """One work node → {"output", "trace_id"?, "input"?, "skipped"?}."""
        c = ctx(item, round_)
        if n.kind in ("agent", "tool"):
            count_call(n)
            text = render(n.input or "{{input}}", **c)
            if n.approval:
                ok = await approve(n, text) if approve else True
                if not ok:
                    raise FlowError(n.id, "승인되지 않았습니다")
            attempts = 1 + (n.retries if n.on_error == "retry" else 0)
            last: Exception | None = None
            for _ in range(attempts):
                try:
                    if n.kind == "agent":
                        r = await asyncio.wait_for(call_agent(n, text), timeout=n.timeout_s)
                        return {"output": shape_output(n, r.get("answer") or ""), "trace_id": r.get("trace_id"),
                                "input": text}
                    if call_tool is None:
                        raise FlowError(n.id, "이 실행 방식에서는 도구를 부를 수 없습니다")
                    r = await asyncio.wait_for(call_tool(n, text), timeout=n.timeout_s)
                    return {"output": shape_output(n, r), "input": text}
                except FlowError:
                    raise
                except Exception as e:  # noqa: BLE001 — retried, then reported on the node
                    last = e
            raise FlowError(n.id, f"{type(last).__name__}: {str(last)[:300]}" if last else "실패")
        if n.kind == "llm":
            count_call(n)
            if call_llm is None:
                raise FlowError(n.id, "이 실행 방식에서는 모델을 부를 수 없습니다")
            text = render(n.input or "{{input}}", **c)
            msgs = ([{"role": "system", "content": render(n.instructions, **c)}] if n.instructions.strip() else []) + \
                [{"role": "user", "content": text}]
            ans = await asyncio.wait_for(call_llm(n, msgs), timeout=n.timeout_s)
            return {"output": shape_output(n, ans), "input": text}
        if n.kind == "code":
            if n.lang == "set":
                return {"output": render(n.template, **c)}
            if n.lang == "sql":
                if call_sql is None:
                    raise FlowError(n.id, "이 실행 방식에서는 SQL 을 돌릴 수 없습니다")
                count_call(n)
                sql = render(n.code, **c)
                if SQL_INPUT.search(n.code):  # :input = 넘길 입력을 SQL 매개변수로 (값을 SQL 글에 끼우지 않음)
                    text = render(n.input or "{{input}}", **c)
                    return {"output": await asyncio.wait_for(call_sql(n, sql, {"input": text}), timeout=n.timeout_s),
                            "input": text}
                return {"output": await asyncio.wait_for(call_sql(n, sql), timeout=n.timeout_s)}
            return {"output": "", "skipped": "Python 코드는 예약 · 배치 실행과 내보낸 코드에서만 돕니다"}
        if n.kind == "approval":
            text = render(n.message or "{{input}}", **c)
            ok = await approve(n, text) if approve else True
            if not ok:
                raise FlowError(n.id, "승인되지 않았습니다")
            return {"output": text}
        if n.kind in ("transform", "output", "join"):
            if n.kind == "join" and not n.template:
                return {"output": "\n\n".join(outputs.get(p, "") for p, _ in preds.get(n.id, []) if outputs.get(p))}
            return {"output": render(n.template or "{{input}}", **c)}
        if n.kind == "input":
            return {"output": user_input}
        if n.kind == "parallel":
            return {"output": outputs.get(next(iter(p for p, _ in preds.get(n.id, []))), user_input)
                    if preds.get(n.id) else user_input}
        raise FlowError(n.id, f"알 수 없는 노드 종류 {n.kind}")

    async def route(n: Node) -> tuple[str | None, str]:
        """모델 호출 node with several labelled ways out → the target the model picks (None = none matched)."""
        outs = [(b, labels.get((n.id, b), "")) for a, b, _ in edges if a == n.id]
        if len(outs) <= 1 or call_llm is None:
            return None, ""
        names = [lb or b for b, lb in outs]
        msgs = [{"role": "system", "content": ROUTE_SYS},
                {"role": "user", "content": "갈래: " + " · ".join(names) + f"\n\n질문: {user_input[:2000]}\n\n"
                                            f"방금 결과: {outputs.get(n.id, '')[:3000]}"}]
        count_call(n)
        ans = await call_llm(n, msgs)
        i = pick_label(ans, names)
        return (outs[i][0] if i >= 0 else outs[0][0]), names[i if i >= 0 else 0]

    async def run_one(n: Node, visit: int = 1) -> list[dict]:
        evs: list[dict] = []
        t0 = time.monotonic()
        rnd = {"round": visit} if visit > 1 else {}
        try:
            if n.kind == "condition":
                ok = await evaluate(n.condition or Condition(), ctx(), judge)
                branch_taken[n.id] = "true" if ok else "false"
                outputs[n.id] = "true" if ok else "false"
                evs.append({"type": "node_done", "node": n.id, "output": outputs[n.id], "branch": outputs[n.id],
                            "ms": int((time.monotonic() - t0) * 1000), **rnd})
            elif n.kind == "loop":
                evs.extend(await run_loop(n))
            else:
                r = await work(n)
                outputs[n.id] = r["output"]
                write_state(wf, st, n.save_as, r["output"])
                ev = {"type": "node_done", "node": n.id, "output": r["output"][:4000], "input": r.get("input", "")[:2000],
                      "trace_id": r.get("trace_id"), "ms": int((time.monotonic() - t0) * 1000), **rnd}
                if r.get("skipped"):
                    ev["note"] = r["skipped"]
                if n.kind == "llm":
                    to, lb = await route(n)
                    if to:
                        branch_taken[n.id] = to
                        ev["branch"] = lb
                if n.save_as:
                    ev["state"] = {n.save_as: st.get(n.save_as)}
                evs.append(ev)
            status[n.id] = "ok"
        except FlowError as e:
            status[n.id] = "error"
            outputs[n.id] = ""
            evs.append({"type": "node_error", "node": e.node or n.id, "error": str(e), "ms": int((time.monotonic() - t0) * 1000)})
        except Exception as e:  # noqa: BLE001
            status[n.id] = "error"
            outputs[n.id] = ""
            evs.append({"type": "node_error", "node": n.id, "error": f"{type(e).__name__}: {str(e)[:300]}",
                        "ms": int((time.monotonic() - t0) * 1000)})
        return evs

    async def run_loop(n: Node) -> list[dict]:
        lp = n.loop
        assert lp is not None
        evs: list[dict] = []
        chain = [on[b] for b in lp.body if b in on]
        if lp.mode == "for_each":
            raw = render(lp.items, **ctx())
            try:
                items = json.loads(raw)
            except ValueError:
                items = [s.strip() for s in raw.splitlines() if s.strip()]
            if not isinstance(items, list):
                items = [items]
            items = items[: max(1, lp.max_iterations * 10)]
            sem = asyncio.Semaphore(lp.concurrency)
            body_node = chain[0]

            async def one(i: int, it: Any) -> str:
                async with sem:
                    r = await work(body_node, item=it if isinstance(it, str) else json.dumps(it, ensure_ascii=False), round_=i + 1)
                    return r["output"]
            res = await asyncio.gather(*(one(i, it) for i, it in enumerate(items)))
            outputs[body_node.id] = json.dumps(res, ensure_ascii=False)
            outputs[n.id] = outputs[body_node.id]
            evs.append({"type": "node_done", "node": body_node.id, "output": outputs[body_node.id][:4000], "rounds": len(items)})
            evs.append({"type": "node_done", "node": n.id, "output": f"{len(items)}건 처리", "rounds": len(items)})
            return evs
        rounds = 0
        for k in range(1, lp.max_iterations + 1):
            rounds = k
            for b in chain:
                t0 = time.monotonic()
                r = await work(b, round_=k)
                outputs[b.id] = r["output"]
                write_state(wf, st, b.save_as, r["output"])
                evs.append({"type": "node_done", "node": b.id, "output": r["output"][:4000], "round": k,
                            "trace_id": r.get("trace_id"), "ms": int((time.monotonic() - t0) * 1000)})
            if lp.until and await evaluate(lp.until, ctx(round_=k), judge):
                break
        outputs[n.id] = outputs.get(chain[-1].id, "") if chain else ""
        evs.append({"type": "node_done", "node": n.id, "output": f"{rounds}회 반복", "rounds": rounds})
        return evs

    def finish(ok: bool, **kw) -> dict:
        out = {"type": "done", "ok": ok, "calls": calls["n"], "ms": int((time.monotonic() - t_flow) * 1000), **kw}
        if st:
            out["state"] = st
        return out

    out_node = next((n for n in on.values() if n.kind == "output"), None)
    if has_cycle(wf) or any(n.kind == "llm" and sum(1 for a, _, _ in edges if a == n.id) > 1 for n in on.values()):
        # ── step mode (LangGraph-like super-steps) ──
        start = next((n.id for n in on.values() if n.kind == "input"), sched[0] if sched else None)
        active = [start] if start else []
        visits: dict[str, int] = {}
        steps = 0
        while active:
            steps += 1
            if steps > wf.max_steps:
                yield finish(False, error=f"반복 한도 {wf.max_steps}걸음을 넘었습니다 — 되돌아가는 연결의 멈출 조건을 확인하세요",
                             node=active[0])
                return
            for nid in active:
                visits[nid] = visits.get(nid, 0) + 1
                yield {"type": "node_start", "node": nid, "step": steps}
            results = await asyncio.gather(*(run_one(on[nid], visits[nid]) for nid in active))
            nxt: list[str] = []
            for nid, evs in zip(active, results, strict=True):
                failed = None
                for e in evs:
                    yield e
                    if e["type"] == "node_error" and on[nid].on_error != "continue":
                        failed = e
                if failed:
                    yield finish(False, error=failed["error"], node=failed["node"])
                    return
                n = on[nid]
                if out_node is not None and nid == out_node.id:
                    yield finish(True, answer=outputs.get(nid, ""), steps=steps)
                    return
                for a, b, br in edges:
                    if a != nid or b not in on or b in members:
                        continue
                    if n.kind == "condition" and br in ("true", "false") and branch_taken.get(nid) != br:
                        continue
                    if n.kind == "llm" and nid in branch_taken and branch_taken[nid] != b:
                        continue
                    if b not in nxt:
                        nxt.append(b)
            active = nxt
        yield finish(True, answer=outputs.get(out_node.id, "") if out_node else "", steps=steps)
        return

    # ── wave mode (DAG) ──
    def active_(nid: str) -> bool | None:
        """None = not decided yet; True = run; False = skip (branch not taken · upstream skipped · upstream failed)."""
        ps = preds.get(nid, [])
        if not ps:
            return True
        if any(p not in status for p, _ in ps):
            return None
        n = on[nid]
        live = []
        for p, br in ps:
            pn = on[p]
            if status[p] == "skipped":
                live.append(False)
            elif status[p] == "error":
                live.append(pn.on_error == "continue")
            elif pn.kind == "condition" and br in ("true", "false"):
                live.append(branch_taken.get(p) == br)
            else:
                live.append(True)
        if n.kind == "join" and n.join and n.join.mode == "all_success":
            return all(live)
        return any(live)

    pending = list(sched)
    while pending:
        ready, skip = [], []
        for nid in pending:
            a = active_(nid)
            if a is True:
                ready.append(nid)
            elif a is False:
                skip.append(nid)
        for nid in skip:
            status[nid] = "skipped"
            pending.remove(nid)
            yield {"type": "node_skip", "node": nid}
        if not ready:
            if skip:
                continue
            raise FlowError(None, "진행할 수 없는 노드가 남았습니다")
        for nid in ready:
            pending.remove(nid)
            yield {"type": "node_start", "node": nid}
        results = await asyncio.gather(*(run_one(on[nid]) for nid in ready))
        failed = None
        for evs in results:
            for e in evs:
                yield e
                if e["type"] == "node_error" and on.get(e["node"]) is not None and on[e["node"]].on_error != "continue":
                    failed = e
        if failed:
            for nid in pending:
                yield {"type": "node_skip", "node": nid, "reason": "앞 노드 실패"}
            yield finish(False, error=failed["error"], node=failed["node"])
            return
    answer = ""
    if out_node is not None:
        answer = outputs.get(out_node.id, "")
    elif sched:
        answer = outputs.get(sched[-1], "")
    yield finish(True, answer=answer)
