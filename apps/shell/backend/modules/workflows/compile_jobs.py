"""Workflow → Lakeflow Jobs settings (docs/impl-workflows.md 5장). Pure: no SDK, no I/O.

Every work node is a ``spark_python_task`` running ``jobs/workflows_task/main.py --kind <kind>``; the result is the task
value ``response``. Branches are native ``condition_task`` · ``depends_on.outcome``, merges are ``run_if``, lists are
``for_each_task``, "until" loops are unrolled (max_iterations) with a condition between rounds.
Templates are resolved at run time by the task (``--refs_b64`` maps node id → [task_key, value_key]).
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass, field
from typing import Any

from agent_spec.workflow import Condition, Node, Workflow, effective_edges, topo_order

OPS = {"eq": "EQUAL_TO", "ne": "NOT_EQUAL", "gt": "GREATER_THAN", "ge": "GREATER_THAN_OR_EQUAL",
       "lt": "LESS_THAN", "le": "LESS_THAN_OR_EQUAL"}
JOIN_RUN_IF = {"all_success": "ALL_SUCCESS", "any_success": "AT_LEAST_ONE_SUCCESS", "all_done": "ALL_DONE"}
PASS_THROUGH = ("input", "parallel")  # no task of their own
TASK_FILE = "jobs/workflows_task/main.py"
DEPENDENCIES = ["databricks-sdk==0.174.0", "httpx"]


def b64(obj: Any) -> str:
    return base64.b64encode(json.dumps(obj, ensure_ascii=False).encode()).decode()


def job_name(project: str, agent_name: str, prefix: str = "as-flow") -> str:
    return f"{prefix}-{project}-{agent_name}"[:100]


def dyn(text: str) -> str:
    """Template → Jobs dynamic value reference (for condition_task operands / for_each inputs)."""
    t = re.sub(r"\{\{\s*nodes\.([a-z][a-z0-9_]*)\.output\s*\}\}", r"{{tasks.\1.values.response}}", text or "")
    t = re.sub(r"\{\{\s*params\.([a-z][a-z0-9_]*)\s*\}\}", r"{{job.parameters.\1}}", t)
    return re.sub(r"\{\{\s*input\s*\}\}", "{{job.parameters.input}}", t)


@dataclass
class Ctx:
    wf: Workflow
    root: str  # workspace path that holds jobs/ (bundle files root)
    warehouse_id: str = ""
    decision_dir: str = ""  # UC Volume folder for 사람 작업 (request · decision files)
    agent_urls: dict[str, dict] = field(default_factory=dict)  # hub://<id> → {"url", "agent_ref"}
    model_service: str = ""  # project model (Unity Gateway) for judge tasks
    tasks: list[dict] = field(default_factory=list)
    # node id → [task_key, value_key] for templates resolved after that node (loops rebind body nodes)
    refs: dict[str, list[str]] = field(default_factory=dict)
    exit_key: dict[str, str] = field(default_factory=dict)  # node id → task key successors depend on


def _python(c: Ctx, key: str, kind: str, node: Node | None, extra: dict | None = None, refs: dict | None = None) -> dict:
    payload: dict[str, Any] = {"kind": kind, "node": node.model_dump(mode="json") if node else None, **(extra or {})}
    if node is not None and node.kind == "agent" and node.target:
        hit = c.agent_urls.get(_hub_ref(node.target.ref)) or {}
        payload["app_url"], payload["agent_ref"] = hit.get("url", ""), hit.get("agent_ref", "")
    if kind in ("judge", "llm"):
        payload["model_service"] = c.model_service
    if c.wf.state:  # 상태 칸 → which nodes write it (the task reads their outputs; append = all, replace = last)
        payload["state"] = {f.name: {"reducer": f.reducer, "type": f.type,
                                     "writers": [n.id for n in c.wf.nodes if n.save_as == f.name and not n.disabled]}
                            for f in c.wf.state}
    if kind == "approval":
        payload["decision_dir"] = c.decision_dir
    params = [f"--root={c.root}", f"--kind={kind}", f"--payload_b64={b64(payload)}",
              f"--refs_b64={b64(refs if refs is not None else dict(c.refs))}", "--input={{job.parameters.input}}",
              "--params_b64={{job.parameters.params_b64}}", "--run_id={{job.run_id}}", f"--task_key={key}"]
    if c.warehouse_id:
        params.append(f"--warehouse_id={c.warehouse_id}")
    t: dict[str, Any] = {"task_key": key, "environment_key": "default",
                         "spark_python_task": {"python_file": f"{c.root.rstrip('/')}/{TASK_FILE}", "parameters": params}}
    if node is not None:
        t["timeout_seconds"] = node.timeout_s
        if node.on_error == "retry" and node.retries:
            t["max_retries"] = node.retries
            t["min_retry_interval_millis"] = 10_000
    return t


def _hub_ref(ref: str) -> str:
    return ref if ref.startswith(("hub://", "https://", "genie://")) else f"hub://{ref}"


def _deps(keys: list[tuple[str, str | None]]) -> list[dict]:
    out = []
    for k, outcome in keys:
        d = {"task_key": k}
        if outcome is not None:
            d["outcome"] = outcome
        out.append(d)
    return out


def _condition_tasks(c: Ctx, key: str, cond: Condition, node: Node | None, refs: dict) -> list[dict]:
    """Native If/else; contains · judge go through a small judge task that answers "true"/"false"."""
    if cond.op in OPS:
        return [{"task_key": key, "condition_task": {"op": OPS[cond.op], "left": _dyn_ref(cond.left, refs),
                                                       "right": _dyn_ref(cond.right, refs)}}]
    jk = f"{key}__judge"
    judge = _python(c, jk, "judge", node, {"condition": cond.model_dump(mode="json")}, refs)
    return [judge, {"task_key": key, "depends_on": [{"task_key": jk}],
                    "condition_task": {"op": "EQUAL_TO", "left": f"{{{{tasks.{jk}.values.response}}}}", "right": "true"}}]


def _dyn_ref(text: str, refs: dict) -> str:
    def node_ref(m: re.Match) -> str:
        tk, vk = refs.get(m.group(1), [m.group(1), "response"])
        return f"{{{{tasks.{tk}.values.{vk}}}}}"
    t = re.sub(r"\{\{\s*nodes\.([a-z][a-z0-9_]*)\.output\s*\}\}", node_ref, text or "")
    return dyn(t)


def compile_workflow(wf: Workflow, *, name: str, root: str, project: str, agent_id: str, warehouse_id: str = "",
                     decision_dir: str = "", agent_urls: dict[str, dict] | None = None, owner: str = "",
                     model_service: str = "") -> dict:
    """Jobs 2.2 ``create`` / ``reset`` settings."""
    c = Ctx(wf=wf, root=root, warehouse_id=warehouse_id, decision_dir=decision_dir, agent_urls=agent_urls or {},
            model_service=model_service)
    edges = effective_edges(wf)
    on = [n for n in wf.nodes if not n.disabled]
    body_of: dict[str, str] = {}
    for n in on:
        if n.kind == "loop" and n.loop:
            for b in n.loop.body:
                body_of[b] = n.id
    top = [n for n in on if n.id not in body_of]
    order = topo_order([n.id for n in top], [e for e in edges if e[0] not in body_of and e[1] not in body_of])
    if order is None:
        raise ValueError("W02 연결이 고리를 이룹니다")
    preds: dict[str, list[tuple[str, str | None]]] = {}
    for a, b, br in edges:
        if a in body_of or b in body_of:
            continue
        preds.setdefault(b, []).append((a, br))
    errors_continue = {n.id for n in on if n.on_error == "continue"}
    for nid in order:
        n = wf.node(nid)
        assert n is not None
        # upstream task keys (pass-through nodes are bypassed to their own upstream)
        up: list[tuple[str, str | None]] = []
        for p, br in preds.get(nid, []):
            up.extend(_upstream_keys(c, p, br, preds))
        up = list(dict.fromkeys(up))
        run_if = None
        if n.kind == "join":
            run_if = JOIN_RUN_IF[(n.join.mode if n.join else "all_success")]
        elif any(p in errors_continue for p, _ in preds.get(nid, [])):
            run_if = "ALL_DONE"
        elif len(up) > 1 and _under_condition(wf, nid, preds):
            run_if = "NONE_FAILED"
        if n.kind in PASS_THROUGH:
            continue
        first = len(c.tasks)
        if n.kind == "condition":
            c.tasks.extend(_condition_tasks(c, n.id, n.condition or Condition(), n, dict(c.refs)))
        elif n.kind == "loop":
            _loop(c, n)
        else:
            if n.approval and n.kind in ("agent", "tool"):
                ak = f"{n.id}__approve"
                c.tasks.append(_python(c, ak, "approval", n, {"for": n.id}))
                c.tasks.append(_python(c, n.id, n.kind, n))
                c.tasks[-1]["depends_on"] = [{"task_key": ak}]
            else:
                c.tasks.append(_python(c, n.id, n.kind, n))
            c.refs[n.id] = [n.id, "response"]
        head = c.tasks[first]
        if up:
            head["depends_on"] = _deps(up) + head.get("depends_on", [])
        if run_if and up:
            head["run_if"] = run_if
        c.exit_key.setdefault(n.id, n.id)
    run = wf.run
    params = [{"name": "input", "default": ""}, {"name": "params_b64", "default": ""}] + \
             [{"name": p.name, "default": p.default} for p in run.parameters if p.name not in ("input", "params_b64")]
    out: dict[str, Any] = {
        "name": name,
        "description": f"Agent Studio 흐름 — 과제 {project}, 원본 = 에이전트 Spec workflow",
        "tags": {"agent_studio": "flow", "agent_studio_flow": agent_id, "agent_studio_project": project},
        "max_concurrent_runs": run.limits.max_concurrent_runs,
        "timeout_seconds": run.limits.timeout_s,
        "parameters": params,
        "tasks": c.tasks,
        "environments": [{"environment_key": "default", "spec": {"environment_version": "4", "dependencies": DEPENDENCIES}}],
        "queue": {"enabled": True},
    }
    if run.limits.budget_policy_id:
        out["budget_policy_id"] = run.limits.budget_policy_id
    if run.schedule and run.mode in ("batch", "both"):
        out["schedule"] = {"quartz_cron_expression": run.schedule.cron, "timezone_id": run.schedule.timezone,
                           "pause_status": "PAUSED" if run.schedule.paused else "UNPAUSED"}
    out |= triggers_of(run)
    nt = run.notifications
    em = {k: v for k, v in (("on_start", nt.on_start), ("on_success", nt.on_success), ("on_failure", nt.on_failure)) if v}
    if em:
        out["email_notifications"] = em
    dest = getattr(nt, "destinations", None) or {}
    hooks = {k: [{"id": d} for d in v[:3]] for k, v in dest.items() if v and k in ("on_start", "on_success", "on_failure")}
    if hooks:  # Databricks notification destinations (Slack · Teams · webhook), max 3 per event
        out["webhook_notifications"] = hooks
    if run.run_as.kind == "service_principal" and run.run_as.application_id:
        out["run_as"] = {"service_principal_name": run.run_as.application_id}
    elif owner:
        out["run_as"] = {"user_name": owner}
    return out


def _upstream_keys(c: Ctx, nid: str, br: str | None, preds: dict) -> list[tuple[str, str | None]]:
    n = c.wf.node(nid)
    if n is not None and n.kind in PASS_THROUGH:
        out: list[tuple[str, str | None]] = []
        for p, pbr in preds.get(nid, []):
            out.extend(_upstream_keys(c, p, pbr, preds))
        return out
    return [(c.exit_key.get(nid, nid), br if n is not None and n.kind == "condition" else None)]


def _under_condition(wf: Workflow, nid: str, preds: dict) -> bool:
    seen, stack = set(), [p for p, _ in preds.get(nid, [])]
    while stack:
        cur = stack.pop()
        if cur in seen:
            continue
        seen.add(cur)
        n = wf.node(cur)
        if n is not None and n.kind == "condition":
            return True
        stack.extend(p for p, _ in preds.get(cur, []))
    return False


def _loop(c: Ctx, n: Node) -> None:
    lp = n.loop
    assert lp is not None
    body = [b for b in lp.body if (bn := c.wf.node(b)) is not None and not bn.disabled]
    if lp.mode == "for_each":
        bn = c.wf.node(body[0])
        assert bn is not None
        inner = _python(c, f"{n.id}__item", bn.kind, bn, {"each": True}, dict(c.refs))
        inner["spark_python_task"]["parameters"].append("--item={{input}}")
        c.tasks.append({"task_key": f"{n.id}__each", "for_each_task": {
            "inputs": _dyn_ref(lp.items, c.refs), "concurrency": lp.concurrency, "task": inner}})
        c.tasks.append(_python(c, n.id, "collect", n, {"each_task": f"{n.id}__each"}))
        c.tasks[-1]["depends_on"] = [{"task_key": f"{n.id}__each"}]
        c.refs[n.id] = [n.id, "response"]
        c.refs[body[0]] = [n.id, "response"]
        return
    # until: unroll rounds; round k body keys <id> (k=1) · <id>__r<k>; check <loop>__c<k> between rounds
    cond = lp.until or Condition()
    last_keys: list[str] = []
    prev_check: str | None = None
    refs = dict(c.refs)
    for k in range(1, lp.max_iterations + 1):
        prev = None
        for b in body:
            bn = c.wf.node(b)
            assert bn is not None
            key = b if k == 1 else f"{b}__r{k}"
            t = _python(c, key, bn.kind, bn, {"round": k}, dict(refs))
            deps = []
            if prev:
                deps.append({"task_key": prev})
            elif prev_check:
                deps.append({"task_key": prev_check, "outcome": "false"})
            if deps:
                t["depends_on"] = deps
            c.tasks.append(t)
            refs[b] = [key, "response"]
            prev = key
        assert prev is not None
        last_keys.append(prev)
        if k < lp.max_iterations:
            ck = f"{n.id}__c{k}"
            ts = _condition_tasks(c, ck, cond, n, dict(refs))
            ts[0].setdefault("depends_on", [{"task_key": prev}])
            c.tasks.extend(ts)
            prev_check = ck
    pick_refs = {b: [b if k == 1 else f"{b}__r{k}", "response"] for b in body for k in range(1, lp.max_iterations + 1)}
    rounds = [{b: (b if k == 1 else f"{b}__r{k}") for b in body} for k in range(1, lp.max_iterations + 1)]
    pick = _python(c, n.id, "pick", n, {"rounds": rounds, "body": body}, pick_refs)
    pick["depends_on"] = [{"task_key": k} for k in last_keys]
    pick["run_if"] = "ALL_DONE"
    c.tasks.append(pick)
    for b in body:
        c.refs[b] = [n.id, b]
    c.refs[n.id] = [n.id, "response"]


def triggers_of(run) -> dict:
    """Jobs ``trigger`` / ``continuous`` from ``run.trigger`` (fields added later are read with defaults)."""
    if run.mode == "interactive":
        return {}
    tr = run.trigger
    kind = tr.kind
    if kind == "file_arrival" and tr.url:
        return {"trigger": {"pause_status": "UNPAUSED", "file_arrival": {"url": tr.url}}}
    if kind == "table_update" and tr.tables:
        return {"trigger": {"pause_status": "UNPAUSED", "table_update": {
            "table_names": tr.tables, "condition": getattr(tr, "table_condition", "ANY_UPDATED")}}}
    if kind == "continuous":
        return {"continuous": {"pause_status": "UNPAUSED"}}
    if kind == "job_completion" and getattr(tr, "job_ids", None):
        return {"trigger": {"pause_status": "UNPAUSED", "job_completion": {
            "jobs": [{"job_id": str(j), "workspace_id": ""} for j in tr.job_ids], "if_status": getattr(tr, "if_status", "SUCCESS")}}}
    if kind == "periodic":
        return {"trigger": {"pause_status": "UNPAUSED", "periodic": {"interval": getattr(tr, "interval", 1),
                                                                     "unit": getattr(tr, "unit", "HOURS")}}}
    return {}
