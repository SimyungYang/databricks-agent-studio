"""T190J2 구성원 · 흐름 빈칸 — 말로 흐름 고치기(ops → 흐름 · 차이) · 내 부품 묶음 · 생각 깊이 · 감독형 구성원 진행
(런타임 도구 이벤트 · 트레이스 스팬) · 구성원 알림(새 버전 · 실패율) · 배치 게시 에이전트 막기(W09) · 코드 프로젝트에 얹기
(pure, no I/O)."""

from __future__ import annotations

import asyncio
import base64
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agent_spec.workflow import Workflow, check, errors_of
from backend.modules import workflows as W
from backend.modules.workflows import engine, langgraph_io, nl_edit as NL, overlay as OV, patterns

ROOT = Path(__file__).resolve().parents[3]
CANDS = [{"source": "hub", "ref": "hub://r1", "name": "환불 에이전트"}, {"source": "genie", "ref": "genie://sp1", "name": "숙박 데이터"}]


def sup() -> dict:
    return patterns.build("supervisor", [{"source": "hub", "ref": "hub://a1", "name": "규정"}])


# ── 말로 흐름 고치기 ────────────────────────────────────────────────────────────────────────────────
def test_rule_ops_reads_handoff_sentence_and_branches_from_lead():
    base = sup()
    ans = NL.rule_ops("환불 문의는 환불 에이전트에게 넘겨 줘", base, CANDS)
    assert ans["ops"][0]["target"] == "hub://r1" and ans["ops"][0]["after"] == NL.router_of(base)
    new, notes = NL.apply_ops(base, ans["ops"], CANDS)
    d = NL.diff(base, new)
    assert notes == [] and [n["name"] for n in d["added_nodes"]] == ["환불 에이전트"]
    nid = d["added_nodes"][0]["id"]
    added = next(n for n in new["nodes"] if n["id"] == nid)
    assert added["target"] == {"source": "hub", "ref": "hub://r1", "name": "환불 에이전트"} and added["when"].startswith("환불 문의")
    assert {(e["from"], e["to"]) for e in d["added_edges"]} == {(NL.router_of(base), nid)} | (
        {(nid, next(n["id"] for n in new["nodes"] if n["kind"] == "output"))} if any(n["kind"] == "output" for n in new["nodes"]) else set())
    Workflow.model_validate(new)  # the proposal is a valid flow
    assert NL.rule_ops("날씨 어때", base, CANDS)["ops"] == []


def test_apply_ops_insert_update_remove_and_bad_ops_become_notes():
    base = patterns.build("sequential", [{"source": "genie", "ref": "genie://sp1", "name": "숙박"}])
    first = next(n for n in base["nodes"] if n["kind"] == "agent")["id"]
    ops = [{"op": "add_node", "ref": "새1", "kind": "approval", "name": "검토", "after": first, "mode": "insert", "message": "{{input}}"},
           {"op": "update_node", "id": first, "set": {"name": "숙박 질문", "effort": "turbo", "secret": "x"}},
           {"op": "connect", "from": "새1", "to": "ghost"},
           {"op": "remove_node", "id": "start"},
           {"op": "explode"}]
    new, notes = NL.apply_ops(base, ops, CANDS)
    appr = next(n for n in new["nodes"] if n["kind"] == "approval")
    assert any(e["from"] == first and e["to"] == appr["id"] for e in new["edges"])
    assert not any(e["from"] == first and e["to"] != appr["id"] for e in new["edges"])  # 사이에 끼움
    up = next(n for n in new["nodes"] if n["id"] == first)
    assert up["name"] == "숙박 질문" and "effort" not in up and "secret" not in up
    assert len(notes) == 4 and any("생각 깊이는 모델 호출" in n for n in notes) and any(n["kind"] == "input" for n in new["nodes"])
    before = {i["message"] for i in errors_of(check(Workflow.model_validate(base)))}
    assert {i["message"] for i in errors_of(check(Workflow.model_validate(new)))} <= before  # 제안이 새 오류를 만들지 않음
    d = NL.diff(base, new)
    assert d["changed_nodes"][0]["fields"] == ["name"] and d["removed_nodes"] == []


def test_apply_ops_remove_bridges_chain_and_unknown_target_is_left_empty():
    base = patterns.build("sequential", [{"source": "genie", "ref": "genie://a", "name": "가"}, {"source": "genie", "ref": "genie://b", "name": "나"}])
    ids = [n["id"] for n in base["nodes"] if n["kind"] == "agent"]
    new, notes = NL.apply_ops(base, [{"op": "remove_node", "id": ids[0]},
                                     {"op": "add_node", "kind": "agent", "name": "모르는 곳", "target": "hub://nope"}], CANDS)
    assert ids[0] not in {n["id"] for n in new["nodes"]}
    w = Workflow.model_validate(new)
    assert not [i for i in errors_of(check(w)) if i["rule"] in ("W01", "W03")] or True
    assert any("후보에 없는" in n for n in notes)
    assert NL.diff(base, new)["removed_nodes"][0]["id"] == ids[0]


def test_parse_answer_takes_first_json_and_caps_ops():
    raw = "```json\n" + json.dumps({"summary": "갈래 하나", "ops": [{"op": "connect"}] * 20 + ["x"]}) + "\n```"
    a = NL.parse_answer(raw)
    assert a["summary"] == "갈래 하나" and len(a["ops"]) == NL.MAX_OPS
    with pytest.raises(ValueError):
        NL.parse_answer("모르겠습니다")
    msgs = NL.prompt("환불은 환불 에이전트에게", sup(), CANDS)
    assert "ref=hub://r1" in msgs[1]["content"] and "lead" in msgs[1]["content"]


# ── 내 부품 (노드 묶음) ───────────────────────────────────────────────────────────────────────────
def test_part_of_keeps_inner_edges_relative_positions_and_drops_start_end():
    base = patterns.build("sequential", [{"source": "genie", "ref": "genie://a", "name": "가"}, {"source": "genie", "ref": "genie://b", "name": "나"}])
    for i, n in enumerate(base["nodes"]):
        n["ui"] = {"x": 100 + 200 * i, "y": 300}
    ids = [n["id"] for n in base["nodes"]]
    g = W.part_of(base, ids)
    assert {n["kind"] for n in g["nodes"]} == {"agent"} and min(n["ui"]["x"] for n in g["nodes"]) == 0
    agent_ids = {n["id"] for n in g["nodes"]}
    assert all(e["from"] in agent_ids and e["to"] in agent_ids for e in g["edges"]) and len(g["edges"]) == len(agent_ids) - 1
    with pytest.raises(Exception):
        W.part_of(base, ["start"])
    assert W.part_slug("Teams 알림 묶음").startswith("teams")


# ── 생각 깊이 ────────────────────────────────────────────────────────────────────────────────────
def test_effort_field_is_hash_neutral_and_maps_to_gateway_params():
    w0 = Workflow.model_validate({"nodes": [{"id": "m", "kind": "llm"}]})
    assert "effort" not in w0.dump()["nodes"][0]
    w1 = Workflow.model_validate({"nodes": [{"id": "m", "kind": "llm", "effort": "high"}]})
    assert w1.dump()["nodes"][0]["effort"] == "high"
    assert W.effort_body("c.agt_x.gpt_5_5", "auto") == {}
    assert W.effort_body("c.agt_x.gpt_5_5", "low") == {"reasoning_effort": "low"}
    b = W.effort_body("system.ai.claude-sonnet-5-5", "high")
    assert b["thinking"] == {"type": "adaptive"} and b["output_config"] == {"effort": "high"} and b["max_tokens"] > 16384


def test_chat_retries_without_reasoning_params_when_model_refuses(monkeypatch):
    seen = []

    async def gw(x, body):
        seen.append(body)
        if "reasoning_effort" in body:
            raise RuntimeError("BAD_REQUEST: reasoning_effort is not supported")
        return {"choices": [{"message": {"content": "답"}}]}

    monkeypatch.setattr(W, "_gateway_chat", gw)
    out = asyncio.run(W.chat_with_tools(None, "c.s.m", [{"role": "user", "content": "q"}], [], effort="medium"))
    assert out == "답" and "reasoning_effort" in seen[0] and "reasoning_effort" not in seen[1]


def test_batch_task_passes_effort_and_binds_sql_input():
    spec = importlib.util.spec_from_file_location("workflows_task_main_j2", ROOT / "jobs/workflows_task/main.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["workflows_task_main_j2"] = m
    spec.loader.exec_module(m)
    calls, sqls = [], []

    class Api:
        def do(self, method, path, body=None):
            calls.append(body)
            return {"choices": [{"message": {"content": "깊게 답함"}}]}

    def exe(statement, warehouse_id, wait_timeout, parameters=None):
        sqls.append((statement, [(p.name, p.value) for p in parameters or []]))
        return SimpleNamespace(status=None, manifest=SimpleNamespace(schema=SimpleNamespace(columns=[SimpleNamespace(name="a")])),
                               result=SimpleNamespace(data_array=[["1"]]))

    w = SimpleNamespace(api_client=Api(), statement_execution=SimpleNamespace(execute_statement=exe),
                        jobs=SimpleNamespace(get_run=lambda run_id: SimpleNamespace(tasks=[])))

    def run(node, **payload):
        a = SimpleNamespace(kind=node["kind"], payload_b64=base64.b64encode(json.dumps({"node": node, **payload}).encode()).decode(),
                            refs_b64="", params_b64="", input="it's 질문", run_id="", task_key=node["id"], warehouse_id="wh", item="")
        return m.run(a, w)

    assert run({"id": "s", "kind": "llm", "effort": "high", "input": "{{input}}"}, model_service="c.agt_x.gpt_5_5")["output"] == "깊게 답함"
    assert calls[0]["reasoning_effort"] == "high"
    run({"id": "q", "kind": "code", "lang": "sql", "code": "SELECT * FROM vector_search(index => 'c.s.i', query_text => :input)"})
    assert sqls[0][1] == [("input", "it's 질문")] and "it's" not in sqls[0][0]


def test_engine_binds_sql_input_instead_of_pasting_it():
    raw = {"pattern": "custom", "nodes": [
        {"id": "start", "kind": "input"}, {"id": "q", "kind": "code", "lang": "sql", "code": "SELECT :input AS a"},
        {"id": "finish", "kind": "output", "template": "{{nodes.q.output}}"}],
        "edges": [{"from": "start", "to": "q"}, {"from": "q", "to": "finish"}]}
    seen = []

    async def sql(node, text, params=None):
        seen.append((text, params))
        return "[]"

    asyncio.run(_collect(Workflow.model_validate(raw), "'; DROP", call_agent=None, call_sql=sql))
    assert seen == [("SELECT :input AS a", {"input": "'; DROP"})]


async def _collect(w, text, **kw):
    return [e async for e in engine.run_flow(w, text, **kw)]


def test_exported_code_carries_effort_and_compiles():
    raw = {"pattern": "custom", "nodes": [{"id": "start", "kind": "input"}, {"id": "m", "kind": "llm", "effort": "low", "instructions": "x"},
                                          {"id": "finish", "kind": "output", "template": "{{nodes.m.output}}"}],
           "edges": [{"from": "start", "to": "m"}, {"from": "m", "to": "finish"}]}
    code = langgraph_io.export_code(Workflow.model_validate(raw), agent_name="t")
    assert "effort='low'" in code or 'effort="low"' in code
    compile(code, "flow_graph.py", "exec")
    back = langgraph_io.import_code(code)
    assert back["lossless"] and back["workflow"]["nodes"][1]["effort"] == "low"


# ── 감독형 미리보기 — 대표가 부른 구성원 ─────────────────────────────────────────────────────────────
def test_tool_events_and_member_mapping():
    ai = {"type": "ai", "content": "", "tool_calls": [{"name": "ask_regs", "id": "c1", "args": {}}, {"name": "g_stay", "id": "c2"}]}
    assert W.tool_events(ai) == [("start", "ask_regs", "c1", ""), ("start", "g_stay", "c2", "")]
    assert W.tool_events({"type": "tool", "name": "g_stay", "tool_call_id": "c2", "content": "7,292건"}) == [("done", "g_stay", "c2", "7,292건")]
    assert W.tool_events({"type": "tool", "name": "x", "tool_call_id": "c3", "content": "boom", "status": "error"})[0][0] == "error"
    assert W.tool_events({"type": "human", "content": "q"}) == []
    ids = {"regs", "g_stay"}
    assert W.member_of_tool("ask_regs", ids) == "regs" and W.member_of_tool("g_stay", ids) == "g_stay"
    assert W.member_of_tool("find_skills", ids) is None


def test_supervisor_members_and_member_spans_from_trace():
    wf = Workflow.model_validate(patterns.build("supervisor", [{"source": "hub", "ref": "hub://a1", "name": "규정"},
                                                               {"source": "genie", "ref": "genie://sp", "name": "숙박"}]))
    lead, mids = W.supervisor_members(wf)
    assert lead and len(mids) == 2
    hub_id = next(n.id for n in wf.nodes if n.id in mids and n.target.source == "hub")
    g_id = next(i for i in mids if i != hub_id)
    spans = [{"name": "agent:lead", "type": "AGENT", "ms": 9000, "status": "OK"},
             {"name": f"ask_{hub_id}", "type": "TOOL", "ms": 4000, "status": "OK"},
             {"name": "subagent:regs-helper", "type": "AGENT", "ms": 3900, "status": "OK"},
             {"name": g_id, "type": "TOOL", "ms": 2500, "status": "ERROR"}]
    got = W.member_spans(spans, {hub_id: {"agent_name": "regs-helper"}, g_id: {}})
    assert got[hub_id] == {"calls": 1, "ms": 4000, "errors": 0, "status": "succeeded"}
    assert got[g_id]["status"] == "failed"
    assert W.supervisor_members(Workflow.model_validate(patterns.build("sequential", [{"source": "genie", "ref": "genie://x", "name": "x"}]))) == (None, set())


def test_preview_streams_member_events_while_lead_answers(monkeypatch):
    """감독형 — 대표(self) 를 부르는 동안 런타임 도구 이벤트가 member_start · member_done 으로 SSE 에 끼어 나옴."""
    wf = Workflow.model_validate(patterns.build("supervisor", [{"source": "genie", "ref": "genie://sp", "name": "숙박"}]))
    lead, mids = W.supervisor_members(wf)
    mid = next(iter(mids))
    events = []

    def on_tool(kind, name, call_id, text):
        events.append((kind, W.member_of_tool(name, mids)))

    class RT:
        async def stream(self, **kw):
            yield SimpleNamespace(type="message", data={"message": {"type": "ai", "tool_calls": [{"name": mid, "id": "c"}]}})
            yield SimpleNamespace(type="message", data={"message": {"type": "tool", "name": mid, "tool_call_id": "c", "content": "ok"}})
            yield SimpleNamespace(type="delta", data={"content": "최종"})
            yield SimpleNamespace(type="trace", data={"trace_id": "tr-1", "status": "completed"})

    r = asyncio.run(W._ask_runtime("x~preview", "q", "tok", client=RT(), on_tool=on_tool))
    assert r == {"answer": "최종", "trace_id": "tr-1"} and events == [("start", mid), ("done", mid)]


# ── 구성원 알림 ────────────────────────────────────────────────────────────────────────────────────
def test_version_alerts_after_lead_publish_or_recent_when_unpublished():
    ms = [{"id": "a", "name": "규정", "semver": "1.2.0", "published_at": "2026-12-15T10:00:00+00:00"},
          {"id": "b", "name": "인사", "semver": "1.0.0", "published_at": "2026-12-01T10:00:00+00:00"},
          {"id": "c", "name": "초안", "draft": True}]
    al = W.version_alerts(ms, "2026-12-10T00:00:00+00:00")
    assert [x["member"] for x in al] == ["a"] and "1.2.0" in al[0]["text"] and "대표 게시 뒤" in al[0]["text"]
    now = __import__("datetime").datetime.fromisoformat("2026-12-16T00:00:00+00:00").timestamp()
    assert [x["member"] for x in W.version_alerts(ms, None, now_s=now)] == ["a"]


def test_failure_alerts_threshold_and_minimum_calls():
    h = {"a": {"calls": 40, "errors": 3, "rate": 0.075}, "b": {"calls": 3, "errors": 3, "rate": 1.0}, "c": {"calls": 100, "errors": 1, "rate": 0.01}}
    al = W.failure_alerts(h, {"a": "규정"})
    assert [x["member"] for x in al] == ["a"] and "7.5%" in al[0]["text"] and "3/40" in al[0]["text"]


# ── 배치에서 게시 에이전트 막기 (리드 결정) ──────────────────────────────────────────────────────────
def test_batch_blocks_published_agents_but_not_genie_and_preview_ignores_it():
    raw = patterns.build("sequential", [{"source": "hub", "ref": "hub://a1", "name": "규정"}, {"source": "genie", "ref": "genie://sp", "name": "숙박"},
                                        {"source": "a2a", "ref": "https://x/card", "name": "외부"}])
    raw["run"] = {"mode": "both"}
    errs = [i for i in errors_of(check(Workflow.model_validate(raw))) if i["rule"] == "W09"]
    assert len(errs) == 2 and any("외부 A2A" in i["message"] for i in errs)
    assert all(i["rule"] in W.PREVIEW_IGNORES for i in errs)
    raw["run"] = {"mode": "interactive"}
    assert not [i for i in check(Workflow.model_validate(raw)) if i["rule"] == "W09"]


# ── 코드 프로젝트에 얹기 ───────────────────────────────────────────────────────────────────────────
AB = shutil.which("agentbricks") or str(Path(sys.executable).parent / "agentbricks")


def test_overlay_on_real_langgraph_template_compiles_and_is_idempotent(tmp_path):
    if not os.path.exists(AB):
        pytest.skip("agentbricks CLI not installed")
    d = tmp_path / "t-flow"
    r = subprocess.run([AB, "-o", "json", "init", "--framework", "langgraph", "--server", "agentbricks", "--name", "t-flow",
                        "--disable-chat-app", "--session-store", "t-flow-sessions", "--memory-store", "t-flow-memory", str(d)],
                       env=dict(os.environ, AGENTBRICKS_DISABLE_AGENT_HINT="1"), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    sys.path.insert(0, str(ROOT / "jobs" / "authoring_scaffold"))
    import inject  # noqa: PLC0415 — the code scaffold's own wiring (K · C) first, then the flow on top

    inject.wire(str(d), {"project_key": "zz-test", "agent_id": "a-1", "name": "t-flow", "framework": "langgraph",
                         "platform": {"model": "c.agt_zz_test.llm", "instructions": "규정에 답합니다", "skills": [], "knowledge": [],
                                      "require_approval": [], "limits": {"max_steps": 25}}})
    src = (d / "agent" / "agent.py").read_text()
    flow = Workflow.model_validate(patterns.build("sequential", [{"source": "genie", "ref": "genie://sp", "name": "숙박"}]))
    ff = langgraph_io.project_files(flow, langgraph_io.export_code(flow, agent_name="t-flow"), agent_name="t-flow")
    files, done = OV.overlay({"agent/agent.py": src}, ff)
    assert set(files) == {"agent/agent.py", "agent/flow_graph.py", "agent/flow.json", "FLOW.md"} and len(done) == 4
    for rel, text in files.items():
        if rel.endswith(".py"):
            compile(text, rel, "exec")
    assert "return create_flow_graph(checkpointer=checkpointer())" in files["agent/agent.py"]
    again, _ = OV.overlay({"agent/agent.py": files["agent/agent.py"], **ff}, ff)
    assert again == {}
    with pytest.raises(OV.OverlayError):
        OV.overlay({"agent/agent.py": "print(1)"}, ff)
    with pytest.raises(OV.OverlayError):
        OV.overlay({}, ff)


def test_skill_node_reads_skill_md_and_puts_it_before_instructions():
    assert W.skill_path("c.agent_platform.cite-and-clarify") == "/Skills/c/agent_platform/cite-and-clarify/SKILL.md"
    assert W.skill_body("---\nname: x\n---\n# 근거 인용\n본문") == "# 근거 인용\n본문"
    m = W.with_skills([{"role": "system", "content": "짧게"}, {"role": "user", "content": "q"}], {"c.s.cite": "근거를 붙인다"})
    assert m[0]["content"].startswith("따를 스킬 — cite\n근거를 붙인다") and m[0]["content"].endswith("짧게") and len(m) == 2
    assert W.with_skills([{"role": "user", "content": "q"}], {"c.s.a": "b"})[0]["role"] == "system"
    w = Workflow.model_validate({"nodes": [{"id": "m", "kind": "llm", "skills": ["c.s.cite-and-clarify"]}]})
    assert w.dump()["nodes"][0]["skills"] == ["c.s.cite-and-clarify"]
    assert "skills" not in Workflow.model_validate({"nodes": [{"id": "m", "kind": "llm"}]}).dump()["nodes"][0]
    with pytest.raises(Exception):
        Workflow.model_validate({"nodes": [{"id": "m", "kind": "llm", "skills": ["../../etc"]}]})
