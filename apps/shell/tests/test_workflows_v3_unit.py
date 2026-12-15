"""T190J 구성원 · 흐름 — 부르는 방식 5 · 구성원 동기화 · 그래프 노드(모델 호출 · 코드 · 상태) · 반복 한도 ·
LangGraph 내보내기 · 가져오기 · Jobs 변환 (pure, no I/O)."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_spec.workflow import Workflow, check, errors_of
from backend.errors import Problem
from backend.modules.workflows import MembersIn, apply_members, compile_jobs, engine, langgraph_io, members, patterns

ROOT = Path(__file__).resolve().parents[3]
MS = [{"id": "sales", "source": "hub", "ref": "hub://a1", "name": "판매 실적", "when": "실적 · 달성률 질문"},
      {"id": "stay", "source": "genie", "ref": "genie://sp1", "name": "숙박 데이터", "when": "예약 · 숙박 질문"}]


def wf(raw: dict) -> Workflow:
    return Workflow.model_validate(raw)


def errors(w: Workflow) -> list[dict]:
    return errors_of(check(w))


async def collect(w: Workflow, text: str = "질문", **kw) -> list[dict]:
    return [e async for e in engine.run_flow(w, text, **kw)]


# ── Spec: new fields are hash-neutral ──────────────────────────────────────────────────────────────
def test_new_fields_left_out_of_dump_when_default():
    w = wf(patterns.build("sequential", [{"source": "hub", "ref": "hub://a", "name": "a"}]))
    d = w.dump()
    assert "state" not in d and "max_steps" not in d
    assert all(k not in n for n in d["nodes"] for k in ("when", "instructions", "tools", "lang", "code", "save_as", "model"))
    assert all("label" not in e for e in d["edges"])
    w2 = wf(d | {"state": [{"name": "notes", "reducer": "append"}], "max_steps": 12})
    assert w2.dump()["max_steps"] == 12 and w2.dump()["state"][0]["name"] == "notes"


# ── 부르는 방식 5 · 구성원 ─────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("pattern", members.PATTERN_IDS)
def test_every_call_pattern_builds_a_valid_flow(pattern):
    w = wf(members.build(pattern, MS))
    assert errors(w) == [], check(w)
    ids = {n.id for n in w.nodes}
    assert {"sales", "stay"} <= ids


def test_handoff_uses_when_as_branch_labels_and_lead_fallback():
    w = wf(members.build("handoff", MS))
    labels = {e.to: e.label for e in w.edges if e.from_ == "triage"}
    assert labels == {"sales": "실적 · 달성률 질문", "stay": "예약 · 숙박 질문", "lead": "맞는 곳이 없으면"}


def test_supervisor_fold_uses_when_as_tool_description():
    spec = {"tools": []}
    apply_members(spec, MembersIn(pattern="supervisor", members=MS), "self-id")
    tools = {t["id"]: t for t in spec["tools"]}
    assert tools["sales"]["kind"] == "a2a" and tools["sales"]["description"] == "실적 · 달성률 질문"
    assert tools["stay"]["kind"] == "genie_agent" and tools["stay"]["space_id"] == "sp1"


def test_agent_tools_from_build_tab_are_members_and_not_duplicated():
    spec = {"tools": [{"kind": "genie_agent", "id": "g1", "space_id": "sp9", "description": "매출 질문"},
                      {"kind": "uc_function", "id": "f1", "function": "c.s.f"}]}
    ms = members.members_of(spec)
    assert [(m["id"], m["source"], m["ref"]) for m in ms] == [("g1", "genie", "genie://sp9")]
    apply_members(spec, MembersIn(pattern="supervisor", members=[{**ms[0], "on": True}]), "x")
    assert [t["id"] for t in spec["tools"]].count("g1") == 1 and any(t["id"] == "f1" for t in spec["tools"])
    # turning the member off removes it from the lead's tools
    apply_members(spec, MembersIn(pattern="supervisor", members=[{**ms[0], "on": False}]), "x")
    assert [t["id"] for t in spec["tools"]] == ["f1"]


def test_self_and_duplicate_members_are_refused():
    with pytest.raises(Problem):
        apply_members({}, MembersIn(pattern="supervisor", members=[{"ref": "hub://me", "name": "나"}]), "me")
    with pytest.raises(Problem):
        apply_members({}, MembersIn(pattern="sequential", members=[{"ref": "hub://a"}, {"ref": "hub://a"}]), "me")


def test_sync_keeps_designer_edits_and_only_adds_or_removes_changed_members():
    spec: dict = {}
    apply_members(spec, MembersIn(pattern="sequential", members=MS), "me")
    d = spec["workflow"]
    d["nodes"].append({"id": "note", "kind": "code", "lang": "set", "template": "x", "save_as": "memo", "ui": {"x": 5, "y": 5}})
    d["state"] = [{"name": "memo"}]
    d["edges"].append({"from": "start", "to": "note"})
    d["nodes"][1]["ui"] = {"x": 999, "y": 1}
    third = {"id": "rev", "source": "hub", "ref": "hub://a3", "name": "검토"}
    apply_members(spec, MembersIn(pattern="sequential", members=[MS[0], third]), "me")
    w = wf(spec["workflow"])
    ids = [n.id for n in w.nodes]
    assert "note" in ids and "stay" not in ids and "rev" in ids
    assert w.node("sales").ui.x == 999
    # rev inserted before the final answer: … → sales → rev → finish
    assert ("sales", "rev") in {(e.from_, e.to) for e in w.edges} and w.node("finish").template == "{{nodes.rev.output}}"
    assert errors(w) == []
    # changing the 부르는 방식 rebuilds in that shape
    apply_members(spec, MembersIn(pattern="parallel", members=[MS[0], third]), "me")
    assert spec["workflow"]["pattern"] == "parallel" and "note" not in {n["id"] for n in spec["workflow"]["nodes"]}


def test_rule_text_reads_real_limits():
    assert "최대 30" in members.rule_text(members.build("supervisor", MS))
    assert "최대 3번" in members.rule_text(members.build("review_loop", MS))
    assert members.rule_text(None).startswith("서브에이전트 없음")


# ── 그래프 노드 · 반복 한도 (engine) ─────────────────────────────────────────────────────────────────
def graph(**kw) -> dict:
    base = {"pattern": "custom", "state": [{"name": "notes", "reducer": "append"}, {"name": "topic"}],
            "nodes": [{"id": "start", "kind": "input"},
                      {"id": "pick", "kind": "llm", "instructions": "고르기", "input": "{{input}}"},
                      {"id": "memo", "kind": "code", "lang": "set", "template": "본 것: {{input}}", "save_as": "notes"},
                      {"id": "ask", "kind": "agent", "target": {"source": "genie", "ref": "genie://s", "name": "g"},
                       "input": "{{state.notes}}"},
                      {"id": "finish", "kind": "output", "template": "{{nodes.ask.output}}|{{state.notes}}"}],
            "edges": [{"from": "start", "to": "pick"}, {"from": "pick", "to": "memo", "label": "메모"},
                      {"from": "pick", "to": "ask", "label": "묻기"}, {"from": "memo", "to": "pick"},
                      {"from": "ask", "to": "finish"}]}
    return base | kw


def test_graph_checks_router_labels_cycles_and_state():
    w = wf(graph())
    assert errors(w) == [] and any(i["rule"] == "W02" and i["level"] == "warn" for i in check(w))
    bad = graph()
    bad["edges"][1]["label"] = ""
    assert "W04" in {i["rule"] for i in errors(wf(bad))}
    bad = graph(state=[])
    assert any("상태 칸" in i["message"] for i in errors(wf(bad)))
    batch = graph(run={"mode": "batch"})
    rules = {i["rule"] for i in errors(wf(batch))}
    assert {"W02", "W05"} <= rules


def test_step_mode_routes_with_the_model_loops_back_and_writes_state():
    picks = iter(["메모", "묻기"])

    async def llm(node, msgs):
        if msgs[0]["content"].startswith("다음 갈래"):
            return next(picks)
        return "생각"

    async def agent(node, text):
        return {"answer": f"genie<{text}>"}

    evs = asyncio.run(collect(wf(graph()), "환불", call_agent=agent, call_llm=llm))
    done = evs[-1]
    assert done["ok"], done
    assert done["answer"] == 'genie<["본 것: 환불"]>|["본 것: 환불"]'
    assert done["state"]["notes"] == ["본 것: 환불"] and done["steps"] == 6
    assert [e["node"] for e in evs if e["type"] == "node_start"] == ["start", "pick", "memo", "pick", "ask", "finish"]
    assert next(e for e in evs if e["type"] == "node_done" and e["node"] == "pick").get("branch") == "메모"
    assert any(e.get("round") == 2 for e in evs if e["type"] == "node_done" and e["node"] == "pick")


def test_max_steps_stops_a_flow_that_never_leaves_the_loop():
    async def llm(node, msgs):
        return "메모"

    evs = asyncio.run(collect(wf(graph(max_steps=5)), call_agent=None, call_llm=llm))
    assert evs[-1]["ok"] is False and "반복 한도 5" in evs[-1]["error"]


def test_code_nodes_sql_runs_python_is_skipped_in_preview():
    raw = {"pattern": "custom", "nodes": [
        {"id": "start", "kind": "input"},
        {"id": "q", "kind": "code", "lang": "sql", "code": "SELECT '{{input}}' AS a"},
        {"id": "py", "kind": "code", "lang": "python", "code": "result = 1"},
        {"id": "finish", "kind": "output", "template": "{{nodes.q.output}}"}],
        "edges": [{"from": "start", "to": "q"}, {"from": "q", "to": "py"}, {"from": "py", "to": "finish"}]}
    seen = []

    async def sql(node, text):
        seen.append(text)
        return '[{"a": "x"}]'

    evs = asyncio.run(collect(wf(raw), "x", call_agent=None, call_sql=sql))
    assert seen == ["SELECT 'x' AS a"] and evs[-1]["answer"] == '[{"a": "x"}]'
    assert "Python" in next(e for e in evs if e.get("node") == "py" and e["type"] == "node_done")["note"]
    assert any(i["level"] == "warn" and i["node"] == "py" for i in check(wf(raw)))


def test_pick_label_matches_exact_then_contains():
    assert engine.pick_label("묻기", ["메모", "묻기"]) == 1
    assert engine.pick_label("'메모' 로 갑니다", ["메모", "묻기"]) == 0
    assert engine.pick_label("모름", ["메모", "묻기"]) == -1


# ── LangGraph 내보내기 · 가져오기 ────────────────────────────────────────────────────────────────────
def load(code: str):
    mod = types.ModuleType("flow_graph_t")
    sys.modules["flow_graph_t"] = mod
    exec(compile(code, "flow_graph.py", "exec"), mod.__dict__)  # noqa: S102 — generated code under test
    return mod


@pytest.mark.parametrize("pattern", members.PATTERN_IDS)
def test_exported_code_compiles_with_langgraph(pattern):
    pytest.importorskip("langgraph")
    code = langgraph_io.export_code(wf(members.build(pattern, MS)), agent_name="t", model_service="c.s.m")
    mod = load(code)
    assert type(mod.create_flow_graph()).__name__ == "CompiledStateGraph"
    back = langgraph_io.import_code(code)
    assert back["lossless"] and back["workflow"]["pattern"] == pattern


def test_exported_graph_runs_sequential_and_router_flows_like_the_engine():
    pytest.importorskip("langgraph")
    mod = load(langgraph_io.export_code(wf(members.build("sequential", MS)), agent_name="t"))
    mod.call_agent_app = lambda ref, t: f"A({t})"
    mod.call_genie = lambda s, t: f"G({t})"
    out = mod.create_flow_graph().invoke({"input": "q"}, {"recursion_limit": mod.MAX_STEPS})
    assert out["messages"][-1].content == "G(A(q))"
    mod = load(langgraph_io.export_code(wf(graph()), agent_name="t"))
    picks = iter([0, 1])
    mod.choose = lambda labels, q, r: next(picks)
    mod.call_model = lambda *a, **k: "생각"
    mod.call_genie = lambda s, t: f"G({t})"
    out = mod.create_flow_graph().invoke({"input": "환불"}, {"recursion_limit": 25})
    assert out["messages"][-1].content == 'G(["본 것: 환불"])|["본 것: 환불"]'


def test_import_hand_written_langgraph():
    src = '''
from typing import Annotated, TypedDict
import operator
from langgraph.graph import END, START, StateGraph
class State(TypedDict):
    messages: list
    stores: Annotated[list, operator.add]
def classify(state):
    """질문을 재고 · 배송으로 나눕니다"""
    return {}
def route(state):
    return "stock"
def ask(state):
    interrupt({"q": 1})
    return {}
def answer(state):
    return {"m": llm.invoke(state["messages"])}
g = StateGraph(State)
g.add_node("classify", classify)
g.add_node("stock", ToolNode([part_stock]))
g.add_node("ask", ask)
g.add_node("answer", answer)
g.add_edge(START, "classify")
g.add_conditional_edges("classify", route, {"stock": "stock", "human": "ask"})
g.add_edge("stock", "answer")
g.add_edge("ask", "answer")
g.add_edge("answer", END)
app = g.compile()
app.invoke({}, {"recursion_limit": 12})
'''
    r = langgraph_io.import_code(src)
    w = wf(r["workflow"])
    kinds = {n.id: n.kind for n in w.nodes}
    assert kinds["classify"] == "code" and kinds["stock"] == "tool" and kinds["ask"] == "approval" and kinds["answer"] == "llm"
    assert w.max_steps == 12 and [(s.name, s.reducer) for s in w.state] == [("stores", "append")]
    router = next(n.id for n in w.nodes if n.kind == "llm" and n.id != "answer")
    assert {e.label for e in w.edges if e.from_ == router} == {"stock", "human"}
    assert "result = classify(state)" in w.node("classify").code
    assert [i["rule"] for i in errors(w)] == ["W08"]  # only: pick the UC function of the tool node
    with pytest.raises(ValueError):
        langgraph_io.import_code("x = 1")


# ── Jobs 변환 · 배치 태스크 ─────────────────────────────────────────────────────────────────────────
def test_jobs_compile_llm_and_code_nodes_with_state_writers():
    raw = {"pattern": "sequential", "state": [{"name": "rows"}], "run": {"mode": "batch"},
           "nodes": [{"id": "start", "kind": "input"},
                     {"id": "rows", "kind": "code", "lang": "sql", "code": "SELECT 1", "save_as": "rows"},
                     {"id": "sum", "kind": "llm", "instructions": "요약", "input": "{{state.rows}}"},
                     {"id": "finish", "kind": "output", "template": "{{nodes.sum.output}}"}],
           "edges": [{"from": "start", "to": "rows"}, {"from": "rows", "to": "sum"}, {"from": "sum", "to": "finish"}]}
    w = wf(raw)
    assert errors(w) == []
    s = compile_jobs.compile_workflow(w, name="zz-flow-t", root="/W", project="zz-test", agent_id="a", model_service="c.s.m")
    t = {x["task_key"]: x for x in s["tasks"]}
    p = t["sum"]["spark_python_task"]["parameters"]
    payload = json.loads(base64.b64decode(next(v for v in p if v.startswith("--payload_b64=")).split("=", 1)[1]))
    assert "--kind=llm" in p and payload["model_service"] == "c.s.m"
    assert payload["state"] == {"rows": {"reducer": "replace", "type": "text", "writers": ["rows"]}}
    assert t["sum"]["depends_on"] == [{"task_key": "rows"}]


def task_mod():
    spec = importlib.util.spec_from_file_location("workflows_task_main_v3", ROOT / "jobs/workflows_task/main.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["workflows_task_main_v3"] = m
    spec.loader.exec_module(m)
    return m


def test_batch_task_runs_llm_set_and_python_code_nodes():
    m = task_mod()
    calls = []

    class Api:
        def do(self, method, path, body=None):
            calls.append(body)
            return {"choices": [{"message": {"content": "요약됨"}}]}

    w = SimpleNamespace(api_client=Api(), jobs=SimpleNamespace(get_run=lambda run_id: SimpleNamespace(tasks=[])))

    def run(node, **payload):
        a = SimpleNamespace(kind=node["kind"], payload_b64=base64.b64encode(json.dumps({"node": node, **payload}).encode()).decode(),
                            refs_b64="", params_b64="", input="질문", run_id="", task_key=node["id"], warehouse_id="", item="")
        return m.run(a, w)

    assert run({"id": "s", "kind": "llm", "instructions": "짧게", "input": "{{input}}"}, model_service="c.s.m")["output"] == "요약됨"
    assert calls[0]["model"] == "c.s.m" and calls[0]["messages"][0] == {"role": "system", "content": "짧게"}
    assert run({"id": "c", "kind": "code", "lang": "set", "template": "<{{input}}>"})["output"] == "<질문>"
    assert run({"id": "p", "kind": "code", "lang": "python", "code": "result = {'n': len(state['input'])}"})["output"] == '{"n": 2}'


def test_canonical_spec_leaves_out_designer_defaults_so_older_jobs_accept_it():
    from agent_spec import validate_spec

    from test_workflows_unit import spec_with

    r = validate_spec(spec_with(wf(members.build("sequential", [{**MS[0], "when": ""}, {**MS[1], "when": ""}])).dump()))
    w = r.spec["spec"]["workflow"]
    assert r.ok and "state" not in w and "max_steps" not in w
    assert not any(k in n for n in w["nodes"] for k in ("when", "task", "choices", "lang", "tools", "save_as"))
    r2 = validate_spec(spec_with(wf(members.build("sequential", MS)).dump()))
    assert any(n.get("when") for n in r2.spec["spec"]["workflow"]["nodes"])  # used fields stay


def test_member_order_follows_the_list():
    spec: dict = {}
    apply_members(spec, MembersIn(pattern="supervisor", members=[MS[1]]), "me")
    apply_members(spec, MembersIn(pattern="supervisor", members=[MS[0], MS[1]]), "me")
    assert [m["id"] for m in members.members_of(spec)] == ["sales", "stay"]
    seq: dict = {}
    apply_members(seq, MembersIn(pattern="sequential", members=MS), "me")
    apply_members(seq, MembersIn(pattern="sequential", members=[MS[1], MS[0]]), "me")
    w = wf(seq["workflow"])
    assert ("start", "stay") in {(e.from_, e.to) for e in w.edges} and w.node("finish").template == "{{nodes.sales.output}}"
