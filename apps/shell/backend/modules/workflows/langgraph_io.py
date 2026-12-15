"""LangGraph 코드 내보내기 · 가져오기 (T190J) — pure, no I/O.

Export: Agent Spec ``workflow`` → ``agent/flow_graph.py`` (a ``StateGraph`` the Agent Bricks CLI LangGraph project can
serve: ``create_agent_graph`` returns ``create_flow_graph(checkpointer())``) + ``agent/flow.json`` (the Spec workflow).
The flow JSON is also embedded in the code, so importing an exported file is lossless.
Import: any LangGraph file — ``StateGraph(State)`` · ``add_node`` · ``add_edge`` · ``add_conditional_edges`` ·
``State(TypedDict)`` are read with ``ast`` (never executed). Plain functions become 코드(Python) nodes holding their own
source; ``interrupt(...)`` → 사람 확인, ``ToolNode`` → 도구, chat-model calls → 모델 호출.
"""

from __future__ import annotations

import ast
import json
import re
import textwrap
from typing import Any

from agent_spec.workflow import Workflow, effective_edges

MARK = "AGENT_STUDIO_FLOW"
PY_TYPE = {"text": "str", "number": "float", "list": "list", "json": "dict"}


def _q(s: str) -> str:
    return json.dumps(s or "", ensure_ascii=False)


def _fn(nid: str) -> str:
    return f"n_{nid}"


def export_code(wf: Workflow, *, agent_name: str, display_name: str = "", model_service: str = "",
                instructions: str = "", agent_urls: dict[str, dict] | None = None) -> str:
    """LangGraph source for the flow. ``agent_urls`` = hub://<id> → {"url", "agent_ref"} (published agent apps)."""
    urls = agent_urls or {}
    on = {n.id: n for n in wf.nodes if not n.disabled}
    edges = [(a, b, br) for a, b, br in effective_edges(wf) if a in on and b in on]
    labels = {(e.from_, e.to): e.label for e in wf.edges}
    body = {b for n in on.values() if n.kind == "loop" and n.loop for b in n.loop.body}
    members = set()
    if wf.pattern == "supervisor":
        members = {n.id for n in on.values() if n.kind == "agent" and n.target and n.target.ref != "self"}
    graph_nodes = [n for n in on.values() if n.id not in body and n.id not in members]
    flow_json = json.dumps(wf.dump(), ensure_ascii=False, indent=1)
    L: list[str] = []
    w = L.append
    w(f'"""{display_name or agent_name} — Agent Studio 흐름에서 내보낸 LangGraph 그래프.')
    w("")
    w("원본은 Agent Studio 의 Agent Spec workflow 입니다 (agent/flow.json). 이 파일을 고친 뒤 Agent Studio 의")
    w("'LangGraph 코드 가져오기'로 다시 올리면 흐름 그림이 바뀝니다.")
    w("Agent Bricks CLI LangGraph 프로젝트에서: agent/agent.py 의 create_agent_graph 가")
    w("    return create_flow_graph(checkpointer=checkpointer())")
    w('를 돌려주게 바꾸면 agentbricks dev · deploy 로 그대로 돕니다.')
    w('"""')
    w("")
    w("from __future__ import annotations")
    w("")
    w("import json")
    w("import operator")
    w("import os")
    w("import re")
    w("from typing import Annotated, Any, TypedDict")
    w("")
    w("from langchain_core.messages import AIMessage")
    w("from langgraph.graph import END, START, StateGraph")
    w("from langgraph.graph.message import add_messages")
    w("from langgraph.types import interrupt")
    w("")
    w(f"MODEL = os.environ.get(\"AGENT_MODEL_SERVICE_AGENT\") or {_q(model_service or 'system.ai.claude-sonnet-5-5')}")
    w("WAREHOUSE_ID = os.environ.get(\"DATABRICKS_WAREHOUSE_ID\", \"\")")
    w(f"MAX_STEPS = {wf.max_steps}  # 반복 한도 (recursion_limit)")
    w(f"PARAMS: dict[str, str] = {json.dumps({p.name: p.default for p in wf.run.parameters}, ensure_ascii=False)}")
    w(f"AGENT_INSTRUCTIONS = {_q(instructions[:6000])}")
    w(f"AGENT_URLS: dict[str, dict] = {json.dumps(urls, ensure_ascii=False)}")
    w("")
    w("")
    w("def _merge(a: dict | None, b: dict | None) -> dict:")
    w("    return {**(a or {}), **(b or {})}")
    w("")
    w("")
    w("class State(TypedDict, total=False):")
    w("    messages: Annotated[list, add_messages]")
    w("    input: str")
    w("    outputs: Annotated[dict, _merge]  # 노드 id → 결과 글")
    for f in wf.state:
        t = PY_TYPE[f.type]
        line = f"    {f.name}: Annotated[list, operator.add]" if f.reducer == "append" else f"    {f.name}: {t}"
        w(line + (f"  # {f.description}" if f.description else ""))
    w("")
    w("")
    w('_TPL = re.compile(r"\\{\\{\\s*([a-z_]+)(?:\\.([a-z0-9_]+))?(?:\\.([a-z0-9_]+))?\\s*\\}\\}")')
    w("")
    w("")
    w("def render(text: str, state: State, item: str | None = None) -> str:")
    w('    """Agent Studio 틀 — {{input}} · {{nodes.<id>.output}} · {{state.<칸>}} · {{params.<이름>}} · {{item}}."""')
    w("    outs = state.get(\"outputs\") or {}")
    w("")
    w("    def sub(m: re.Match) -> str:")
    w("        a, b, c = m.group(1), m.group(2), m.group(3)")
    w("        if a == \"input\":")
    w("            return state.get(\"input\") or \"\"")
    w("        if a == \"item\":")
    w("            return item or \"\"")
    w("        if a == \"nodes\" and b and c == \"output\":")
    w("            return str(outs.get(b, \"\"))")
    w("        if a == \"state\" and b:")
    w("            v = state.get(b, \"\")")
    w("            return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)")
    w("        if a == \"params\" and b:")
    w("            return PARAMS.get(b, \"\")")
    w("        return m.group(0)")
    w("    return _TPL.sub(sub, text or \"\")")
    w("")
    w("")
    w("def _ws():")
    w("    from databricks.sdk import WorkspaceClient")
    w("")
    w("    return WorkspaceClient()")
    w("")
    w("")
    w("def skill_text(refs: list[str]) -> str:")
    w('    """따를 스킬 — UC 스킬 묶음 SKILL.md 를 부를 때 읽음 (머리말 뺌, 사본 없음)."""')
    w("    out = []")
    w("    for ref in refs:")
    w("        c, s, name = ref.split(\".\", 2)")
    w("        text = _ws().files.download(f\"/Skills/{c}/{s}/{name}/SKILL.md\").contents.read().decode(\"utf-8\")")
    w("        out.append(f\"따를 스킬 — {name}\\n\" + re.sub(r\"\\A---\\n.*?\\n---\\n\", \"\", text, count=1, flags=re.S).strip()[:6000])")
    w("    return \"\\n\\n\".join(out)")
    w("")
    w("")
    w("def effort_params(model: str, effort: str) -> dict:")
    w('    """생각 깊이 — Claude = adaptive thinking + output_config.effort, 그 밖 = reasoning_effort, auto = 모델 기본."""')
    w("    if not effort or effort == \"auto\":")
    w("        return {}")
    w("    if \"claude\" in model.lower():")
    w("        return {\"thinking\": {\"type\": \"adaptive\"}, \"output_config\": {\"effort\": effort}}")
    w("    return {\"reasoning_effort\": effort}")
    w("")
    w("")
    w("def call_model(system: str, user: str, model: str | None = None, tools: list[str] | None = None, effort: str = \"auto\") -> str:")
    w('    """모델 호출 — Unity AI Gateway 모델 서비스. tools = UC 함수 이름 (있으면 모델이 골라 부름)."""')
    w("    from databricks_langchain import ChatDatabricks")
    w("")
    w("    llm = ChatDatabricks(endpoint=model or MODEL, use_ai_gateway=True, extra_params=effort_params(model or MODEL, effort))")
    w("    if tools:")
    w("        from databricks_langchain import UCFunctionToolkit")
    w("        from langchain.agents import create_agent")
    w("")
    w("        agent = create_agent(model=llm, tools=UCFunctionToolkit(function_names=tools).tools, system_prompt=system or None)")
    w("        r = agent.invoke({\"messages\": [{\"role\": \"user\", \"content\": user}]})")
    w("        return str(r[\"messages\"][-1].content)")
    w("    msgs = ([(\"system\", system)] if system else []) + [(\"user\", user)]")
    w("    return str(llm.invoke(msgs).content)")
    w("")
    w("")
    w("def choose(labels: list[str], question: str, result: str) -> int:")
    w('    """모델이 갈래 이름 하나를 고름 (조건 연결선)."""')
    w("    ans = call_model(\"다음 갈래 이름 중 하나를 골라 그 이름만 그대로 답하세요.\",")
    w("                     \"갈래: \" + \" · \".join(labels) + f\"\\n\\n질문: {question}\\n\\n방금 결과: {result}\").strip().lower()")
    w("    for i, lb in enumerate(labels):")
    w("        if lb.lower() == ans or lb.lower() in ans:")
    w("            return i")
    w("    return 0")
    w("")
    w("")
    w("def call_genie(space_id: str, text: str) -> str:")
    w("    msg = _ws().genie.start_conversation_and_wait(space_id, text)")
    w("    parts = []")
    w("    for att in getattr(msg, \"attachments\", None) or []:")
    w("        if getattr(att, \"text\", None) and att.text.content:")
    w("            parts.append(att.text.content)")
    w("        if getattr(att, \"query\", None) and att.query.query:")
    w("            parts.append((att.query.description or \"\") + \"\\n\" + att.query.query)")
    w("    return \"\\n\\n\".join(parts)")
    w("")
    w("")
    w("def call_agent_app(ref: str, text: str) -> str:")
    w('    """게시된 사내 에이전트 (Databricks App) 를 부름 — 부르는 앱의 신원으로."""')
    w("    import uuid")
    w("")
    w("    import httpx")
    w("")
    w("    hit = AGENT_URLS.get(ref) or {}")
    w("    url = hit.get(\"url\") or ref")
    w("    body = {\"id\": str(uuid.uuid4()), \"session_id\": f\"flow-{uuid.uuid4()}\", \"stream\": False,")
    w("            \"input\": {\"agent_ref\": hit.get(\"agent_ref\") or ref.removeprefix(\"hub://\"), \"channel\": \"flow\",")
    w("                      \"messages\": [{\"role\": \"user\", \"content\": text}]}}")
    w("    r = httpx.post(f\"{url.rstrip('/')}/api/invocations\", json=body, headers=_ws().config.authenticate(), timeout=600)")
    w("    r.raise_for_status()")
    w("    return str((r.json().get(\"output\") or {}).get(\"answer\") or \"\")")
    w("")
    w("")
    w("def run_sql(sql: str) -> str:")
    w("    r = _ws().statement_execution.execute_statement(statement=sql, warehouse_id=WAREHOUSE_ID, wait_timeout=\"50s\")")
    w("    rows = (r.result.data_array if r.result else None) or []")
    w("    cols = [c.name for c in (r.manifest.schema.columns or [])] if r.manifest and r.manifest.schema else []")
    w("    return json.dumps([dict(zip(cols, x, strict=False)) for x in rows], ensure_ascii=False)")
    w("")
    w("")
    w("def call_function(ref: str, args_text: str) -> str:")
    w("    from databricks_langchain import UCFunctionToolkit")
    w("")
    w("    tool = UCFunctionToolkit(function_names=[ref]).tools[0]")
    w("    return str(tool.invoke(json.loads(args_text) if args_text.strip().startswith(\"{\") else {}))")
    w("")
    w("")
    w("def _out(nid: str, text: Any, save_as: str | None = None) -> dict:")
    w("    d: dict[str, Any] = {\"outputs\": {nid: text if isinstance(text, str) else json.dumps(text, ensure_ascii=False)}}")
    w("    if save_as:")
    w("        d[save_as] = [text] if save_as in APPEND else text")
    w("    return d")
    w("")
    w("")
    w(f"APPEND = {json.dumps(sorted(f.name for f in wf.state if f.reducer == 'append'))}")
    w("")

    member_nodes = [on[m] for m in members]

    def node_fn(n) -> list[str]:
        f = [f"def {_fn(n.id)}(state: State, item: str | None = None) -> dict:", f'    """{n.name or n.id} ({n.kind})"""']
        sv = _q(n.save_as) if n.save_as else "None"
        if n.kind == "input":
            f += ["    text = state.get(\"input\") or next((m.content for m in reversed(state.get(\"messages\") or [])",
                  "                                         if getattr(m, \"type\", \"\") == \"human\"), \"\")",
                  f"    return {{\"input\": text, \"outputs\": {{{_q(n.id)}: text}}}}"]
        elif n.kind == "output":
            f += [f"    text = render({_q(n.template or '{{input}}')}, state)",
                  f"    return {{\"outputs\": {{{_q(n.id)}: text}}, \"messages\": [AIMessage(content=text)]}}"]
        elif n.kind in ("transform", "join"):
            f += [f"    return _out({_q(n.id)}, render({_q(n.template or '{{input}}')}, state, item), {sv})"]
        elif n.kind == "parallel":
            f += ["    return {}"]
        elif n.kind == "llm":
            tools = json.dumps(list(n.tools), ensure_ascii=False)
            f += [f"    text = render({_q(n.input or '{{input}}')}, state, item)",
                  f"    ans = call_model({'skill_text(' + json.dumps(list(n.skills), ensure_ascii=False) + ') + chr(10) * 2 + ' if n.skills else ''}"
                  f"render({_q(n.instructions)}, state), text, {_q(n.model) if n.model else 'None'}, {tools}"
                  + (f", effort={_q(n.effort)})" if n.effort != "auto" else ")"),
                  f"    return _out({_q(n.id)}, ans, {sv})"]
        elif n.kind == "agent":
            t = n.target
            text = f"render({_q(n.input or '{{input}}')}, state, item)"
            if t and t.ref == "self":
                tools = [f"_member_tool_{m.id}" for m in member_nodes]
                f += [f"    text = {text}",
                      "    from databricks_langchain import ChatDatabricks",
                      "    from langchain.agents import create_agent",
                      "",
                      f"    agent = create_agent(model=ChatDatabricks(endpoint=MODEL, use_ai_gateway=True), tools=[{', '.join(tools)}],",
                      "                         system_prompt=AGENT_INSTRUCTIONS or None)",
                      "    r = agent.invoke({\"messages\": [{\"role\": \"user\", \"content\": text}]})",
                      f"    return _out({_q(n.id)}, str(r[\"messages\"][-1].content), {sv})"]
            elif t and t.source == "genie":
                f += [f"    return _out({_q(n.id)}, call_genie({_q(t.ref.removeprefix('genie://'))}, {text}), {sv})"]
            else:
                f += [f"    return _out({_q(n.id)}, call_agent_app({_q(t.ref if t else '')}, {text}), {sv})"]
        elif n.kind == "tool":
            ref = n.tool.ref if n.tool else ""
            f += [f"    return _out({_q(n.id)}, call_function({_q(ref)}, render({_q(n.input or '{}')}, state, item)), {sv})"]
        elif n.kind == "approval":
            f += [f"    text = render({_q(n.message or '{{input}}')}, state, item)",
                  "    decision = interrupt({\"message\": text, \"node\": " + _q(n.id) + "})",
                  "    if isinstance(decision, dict) and decision.get(\"decision\") == \"reject\":",
                  "        raise RuntimeError(\"사람 확인에서 반려되었습니다\")",
                  f"    return _out({_q(n.id)}, text, {sv})"]
        elif n.kind == "code":
            if n.lang == "set":
                f += [f"    return _out({_q(n.id)}, render({_q(n.template)}, state, item), {sv})"]
            elif n.lang == "sql":
                f += [f"    return _out({_q(n.id)}, run_sql(render({_q(n.code)}, state, item)), {sv})"]
            else:
                f += ["    # ── 사람이 적은 Python (Agent Studio 코드 노드) — state 를 읽고 result 에 결과를 둡니다 ──",
                      "    result: Any = None",
                      "    _r = globals()[\"render\"]",
                      "    render = lambda t: _r(t, state, item)  # noqa: E731 — 노드 안에서는 render(\"{{...}}\")"]
                f += ["    " + ln if ln.strip() else "" for ln in (n.code or "pass").splitlines()]
                f += [f"    return _out({_q(n.id)}, result if result is not None else \"\", {sv})"]
        elif n.kind == "condition":
            f += ["    return {}"]
        elif n.kind == "loop":
            lp = n.loop
            assert lp is not None
            chain = [b for b in lp.body if b in on]
            if lp.mode == "for_each":
                f += [f"    raw = render({_q(lp.items)}, state)",
                      "    try:",
                      "        items = json.loads(raw)",
                      "    except ValueError:",
                      "        items = [s for s in raw.splitlines() if s.strip()]",
                      "    res = []",
                      "    for it in items if isinstance(items, list) else [items]:",
                      f"        r = {_fn(chain[0])}(state, it if isinstance(it, str) else json.dumps(it, ensure_ascii=False))" if chain else "        r = {}",
                      f"        res.append((r.get(\"outputs\") or {{}}).get({_q(chain[0] if chain else '')}, \"\"))",
                      f"    return _out({_q(n.id)}, json.dumps(res, ensure_ascii=False), {sv})"]
            else:
                cond = lp.until
                f += ["    cur = dict(state)",
                      f"    for _round in range({lp.max_iterations}):"]
                for b in chain:
                    f += [f"        cur = {{**cur, \"outputs\": _merge(cur.get(\"outputs\"), {_fn(b)}(cur).get(\"outputs\"))}}"]
                if cond:
                    f += [f"        if {_cond_expr(cond, 'cur')}:", "            break"]
                last = chain[-1] if chain else n.id
                f += [f"    return {{\"outputs\": _merge(cur.get(\"outputs\"), {{{_q(n.id)}: (cur.get(\"outputs\") or {{}}).get({_q(last)}, \"\")}})}}"]
        else:
            f += ["    return {}"]
        return f

    for n in [*graph_nodes, *[on[b] for b in body if b in on]]:
        L.extend(node_fn(n))
        L += ["", ""]
    for m in member_nodes:
        t = m.target
        call = (f"call_genie({_q(t.ref.removeprefix('genie://'))}, question)" if t and t.source == "genie"
                else f"call_agent_app({_q(t.ref if t else '')}, question)")
        L += ["def _member_tool_factory_" + m.id + "():",
              "    from langchain_core.tools import tool",
              "",
              f"    @tool({_q(m.id)}, description={_q((m.when or m.name or m.id)[:900])})",
              "    def run(question: str) -> str:",
              f"        return {call}",
              "    return run",
              "",
              "",
              f"_member_tool_{m.id} = _member_tool_factory_{m.id}()",
              "", ""]
    # conditions / routers
    routes: list[str] = []
    for n in graph_nodes:
        outs = [(b, br) for a, b, br in edges if a == n.id and b not in members]
        if n.kind == "condition" and n.condition:
            L += [f"def route_{n.id}(state: State) -> str:",
                  f"    return \"true\" if {_cond_expr(n.condition, 'state')} else \"false\"", "", ""]
            mp = {br or "true": b for b, br in outs}
            routes.append(f"    g.add_conditional_edges({_q(n.id)}, route_{n.id}, {_map_src(mp)})")
        elif n.kind == "llm" and len(outs) > 1:
            names = [labels.get((n.id, b)) or b for b, _ in outs]
            L += [f"def route_{n.id}(state: State) -> str:",
                  f"    labels = {json.dumps(names, ensure_ascii=False)}",
                  f"    return labels[choose(labels, state.get(\"input\") or \"\", (state.get(\"outputs\") or {{}}).get({_q(n.id)}, \"\"))]",
                  "", ""]
            routes.append(f"    g.add_conditional_edges({_q(n.id)}, route_{n.id}, {_map_src({nm: b for nm, (b, _) in zip(names, outs, strict=True)})})")
    L += ["def create_flow_graph(checkpointer: Any = None):",
          '    """Compiled LangGraph graph. Invoke with {"input": "..."} or {"messages": [...]};',
          '    pass config {"recursion_limit": MAX_STEPS} (run() does)."""',
          "    g = StateGraph(State)"]
    for n in graph_nodes:
        L.append(f"    g.add_node({_q(n.id)}, {_fn(n.id)})")
    start = next((n.id for n in graph_nodes if n.kind == "input"), graph_nodes[0].id if graph_nodes else None)
    if start:
        L.append(f"    g.add_edge(START, {_q(start)})")
    routed = {n.id for n in graph_nodes if (n.kind == "condition") or
              (n.kind == "llm" and len([1 for a, b, _ in edges if a == n.id and b not in members]) > 1)}
    joins: dict[str, list[str]] = {}
    for a, b, _ in edges:
        if a in routed or a in members or b in members or a in body or b in body:
            continue
        nb = on[b]
        if nb.kind == "join" and (nb.join is None or nb.join.mode == "all_success"):
            joins.setdefault(b, []).append(a)
            continue
        L.append(f"    g.add_edge({_q(a)}, {_q(b)})")
    for b, srcs in joins.items():
        L.append(f"    g.add_edge({json.dumps(srcs)}, {_q(b)})")
    L += routes
    for n in graph_nodes:
        if n.kind == "output":
            L.append(f"    g.add_edge({_q(n.id)}, END)")
    L += ["    return g.compile(checkpointer=checkpointer)", "", "",
          "def run(text: str) -> str:",
          "    out = create_flow_graph().invoke({\"input\": text}, {\"recursion_limit\": MAX_STEPS})",
          "    msgs = out.get(\"messages\") or []",
          "    return str(msgs[-1].content) if msgs else \"\"", "", "",
          "# Agent Studio 가 다시 가져올 때 쓰는 원본 (고치지 마세요 — 그림은 위 코드에서 읽습니다)",
          f"{MARK} = r'''{flow_json}'''", ""]
    return "\n".join(L)


def _map_src(mp: dict[str, str]) -> str:
    return "{" + ", ".join(f"{_q(k)}: {_q(v)}" for k, v in mp.items()) + "}"


def _cond_expr(cond, var: str) -> str:
    left = f"render({_q(cond.left)}, {var})"
    right = f"render({_q(cond.right)}, {var})"
    if cond.op == "contains":
        return f"{right}.lower() in {left}.lower()"
    if cond.op == "judge":
        return f"call_model('질문에 예 또는 아니오로만 답하세요.', render({_q(cond.judge_prompt or '')}, {var}) + '\\n\\n' + {left}).strip().startswith(('예', '네', 'yes'))"
    op = {"eq": "==", "ne": "!=", "gt": ">", "ge": ">=", "lt": "<", "le": "<="}[cond.op]
    if cond.op in ("eq", "ne"):
        return f"{left}.strip() {op} {right}.strip()"
    return f"float({left} or 0) {op} float({right} or 0)"


def project_files(wf: Workflow, code: str, *, agent_name: str) -> dict[str, str]:
    """Files to drop into an Agent Bricks CLI LangGraph project (agentbricks init --framework langgraph)."""
    return {
        "agent/flow_graph.py": code,
        "agent/flow.json": json.dumps(wf.dump(), ensure_ascii=False, indent=2),
        "FLOW.md": textwrap.dedent(f"""\
            # {agent_name} — 흐름 그래프

            1. `agentbricks init --framework langgraph {agent_name}` 로 만든 프로젝트에 이 파일들을 넣습니다
            2. `agent/agent.py` 의 `create_agent_graph` 끝을 아래로 바꿉니다

               ```python
               from agent.flow_graph import create_flow_graph
               return create_flow_graph(checkpointer=checkpointer())
               ```
            3. `agentbricks dev` 로 시험하고 `agentbricks deploy` 로 배포합니다
            """),
    }


# ── import ─────────────────────────────────────────────────────────────────────────────────────────
def import_code(src: str) -> dict:
    """LangGraph source → {"workflow": raw dict, "notes": [...]} (not validated here)."""
    m = re.search(MARK + r"\s*=\s*r?'''(.*?)'''", src, re.S)
    graph_src = src
    if m:
        try:
            raw = json.loads(m.group(1))
            # only lossless when the graph code was not changed after export
            graph_src = src[: m.start()]
            parsed = _parse_graph(graph_src)
            ids = {n["id"] for n in raw.get("nodes") or []}
            if parsed["node_names"] <= ids:
                return {"workflow": raw, "notes": ["Agent Studio 에서 내보낸 흐름을 그대로 가져왔습니다"], "lossless": True}
        except ValueError:
            pass
    p = _parse_graph(graph_src)
    if not p["node_names"]:
        raise ValueError("StateGraph 의 add_node 를 찾지 못했습니다 — LangGraph 그래프 코드를 올리세요")
    notes: list[str] = []
    nodes: list[dict] = [{"id": "start", "kind": "input", "name": "입력", "ui": {"x": 60, "y": 200}}]
    idmap: dict[str, str] = {}
    taken = {"start", "finish"}
    for i, (name, fn) in enumerate(p["nodes"]):
        nid = _safe_id(name, taken)
        idmap[name] = nid
        node = _node_from_fn(nid, name, fn, p["functions"], notes)
        node["ui"] = {"x": 60 + 250 * (1 + i % 4), "y": 80 + 120 * (i // 4)}
        nodes.append(node)
    nodes.append({"id": "finish", "kind": "output", "name": "최종 답", "ui": {"x": 60 + 250 * 5, "y": 200},
                  "template": ""})
    edges: list[dict] = []

    def ref(x: str) -> str:
        return "start" if x == "START" else "finish" if x == "END" else idmap.get(x, "")

    for a, b in p["edges"]:
        for s in (a if isinstance(a, list) else [a]):
            if ref(s) and ref(b):
                edges.append({"from": ref(s), "to": ref(b)})
    by = {n["id"]: n for n in nodes}
    for src_name, fn_name, mapping in p["conditional"]:
        s = ref(src_name)
        if not s:
            continue
        targets = mapping or {}
        if by[s]["kind"] == "llm":
            router = s
        else:
            router = _safe_id(f"{fn_name or src_name}_route", taken)
            doc = (p["functions"].get(fn_name or "") or {}).get("doc") or ""
            nodes.append({"id": router, "kind": "llm", "name": f"{fn_name or '갈래'} 판단", "input": "{{input}}",
                          "instructions": (doc or f"원래 코드의 {fn_name} 함수가 고르던 갈래를 고릅니다")[:2000],
                          "ui": {"x": by[s]["ui"]["x"] + 120, "y": by[s]["ui"]["y"] + 60}})
            by[router] = nodes[-1]
            edges.append({"from": s, "to": router})
            notes.append(f"{fn_name or src_name} 함수의 갈래는 모델이 연결선 이름으로 고르도록 바꿨습니다 — 갈래 이름을 확인하세요")
        for label, tgt in targets.items():
            if ref(tgt):
                edges.append({"from": router, "to": ref(tgt), "label": str(label)[:80]})
    ends = [e["from"] for e in edges if e["to"] == "finish"]
    by["finish"]["template"] = "".join(f"{{{{nodes.{x}.output}}}}" for x in ends if x != "start") or "{{input}}"
    edges = [dict(t) for t in {json.dumps(e, sort_keys=True): e for e in edges}.values()]
    edges = [json.loads(x) for x in dict.fromkeys(json.dumps(e, sort_keys=True) for e in edges)]
    layout(nodes, edges)
    wf = {"pattern": "custom", "nodes": nodes, "edges": edges, "run": {"mode": "interactive"},
          "state": p["state"], "max_steps": p["recursion_limit"] or 25}
    return {"workflow": wf, "notes": notes, "lossless": False}


def layout(nodes: list[dict], edges: list[dict], dx: int = 250, dy: int = 110) -> None:
    """Left-to-right layers by shortest distance from 시작 (ways back do not push nodes right)."""
    level = {"start": 0}
    queue = ["start"]
    while queue:
        cur = queue.pop(0)
        for e in edges:
            if e["from"] == cur and e["to"] not in level:
                level[e["to"]] = level[cur] + 1
                queue.append(e["to"])
    top = max(level.values(), default=0)
    for n in nodes:
        level.setdefault(n["id"], top + 1)
    if "finish" in level:
        level["finish"] = max(level.values()) if level["finish"] < max(level.values()) else level["finish"]
    cols: dict[int, list[str]] = {}
    for n in nodes:
        cols.setdefault(level[n["id"]], []).append(n["id"])
    for lv, ids in cols.items():
        for k, nid in enumerate(ids):
            node = next(n for n in nodes if n["id"] == nid)
            node["ui"] = {"x": 60 + lv * dx, "y": 200 + (k - (len(ids) - 1) / 2) * dy}


def _safe_id(name: str, taken: set[str]) -> str:
    s = re.sub(r"[^a-z0-9_]", "_", (name or "").lower()).strip("_") or "node"
    if not re.match(r"^[a-z]", s):
        s = "n_" + s
    s = s[:36]
    out, i = s, 2
    while out in taken:
        out = f"{s[:33]}_{i}"
        i += 1
    taken.add(out)
    return out


def _const(n: ast.AST) -> Any:
    if isinstance(n, ast.Constant):
        return n.value
    if isinstance(n, ast.Name):
        return n.id  # START / END / function names
    if isinstance(n, ast.Attribute):
        return n.attr
    if isinstance(n, (ast.List, ast.Tuple)):
        return [_const(e) for e in n.elts]
    if isinstance(n, ast.Dict):
        return {_const(k): _const(v) for k, v in zip(n.keys, n.values, strict=False) if k is not None}
    return None


def _parse_graph(src: str) -> dict:
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        raise ValueError(f"파이썬 구문 오류 {e.lineno}행: {e.msg}") from e
    functions: dict[str, dict] = {}
    state: list[dict] = []
    nodes: list[tuple[str, Any]] = []
    edges: list[tuple[Any, str]] = []
    cond: list[tuple[str, str | None, dict]] = []
    limit = None
    lines = src.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            seg = "\n".join(lines[node.lineno - 1: node.end_lineno])
            functions[node.name] = {"src": seg, "doc": ast.get_docstring(node) or "", "node": node}
        if isinstance(node, ast.ClassDef) and node.name.lower().endswith("state") and not state:
            for st in node.body:
                if isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
                    nm = st.target.id
                    if nm in ("messages", "input", "outputs") or not re.match(r"^[a-z][a-z0-9_]{0,39}$", nm):
                        continue
                    ann = ast.unparse(st.annotation)
                    reducer = "append" if "operator.add" in ann or ann.endswith("add]") else "replace"
                    typ = "list" if "list" in ann.lower() else "number" if any(t in ann for t in ("int", "float")) else \
                        "json" if "dict" in ann.lower() else "text"
                    state.append({"name": nm, "type": typ, "reducer": reducer})
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            meth = node.func.attr
            args = node.args
            if meth == "add_node" and args:
                first = _const(args[0])
                if isinstance(first, str) and len(args) > 1:
                    nodes.append((first, args[1]))
                elif isinstance(args[0], ast.Name):  # add_node(fn) → name = fn name
                    nodes.append((args[0].id, args[0]))
            elif meth == "add_edge" and len(args) >= 2:
                edges.append((_const(args[0]), _const(args[1])))
            elif meth == "add_conditional_edges" and len(args) >= 2:
                fn = args[1].id if isinstance(args[1], ast.Name) else None
                mp = _const(args[2]) if len(args) > 2 else None
                if isinstance(mp, list):
                    mp = {x: x for x in mp}
                cond.append((_const(args[0]), fn, mp or {}))
            elif meth == "set_entry_point" and args:
                edges.append(("START", _const(args[0])))
            elif meth == "set_finish_point" and args:
                edges.append((_const(args[0]), "END"))
        if isinstance(node, ast.keyword) and node.arg == "recursion_limit" and isinstance(node.value, ast.Constant):
            limit = int(node.value.value) if isinstance(node.value.value, int) else None
        if isinstance(node, ast.Dict):
            for k, v in zip(node.keys, node.values, strict=False):
                if isinstance(k, ast.Constant) and k.value == "recursion_limit" and isinstance(v, ast.Constant) \
                        and isinstance(v.value, int):
                    limit = v.value
    seen: set[str] = set()
    uniq = []
    for nm, fn in nodes:
        if nm not in seen:
            seen.add(nm)
            uniq.append((nm, fn))
    return {"nodes": uniq, "node_names": seen, "edges": edges, "conditional": cond, "functions": functions,
            "state": state, "recursion_limit": max(1, min(100, limit)) if limit else None}


def _node_from_fn(nid: str, name: str, fn: Any, functions: dict, notes: list[str]) -> dict:
    label = name.replace("_", " ")[:80]
    if isinstance(fn, ast.Call):
        callee = ast.unparse(fn.func)
        if callee.endswith("ToolNode"):
            tools = [ast.unparse(a) for a in (fn.args[0].elts if fn.args and isinstance(fn.args[0], (ast.List, ast.Tuple)) else [])]
            notes.append(f"{name}: 도구 노드 — 부를 UC 함수를 고르세요 ({', '.join(tools)[:80]})")
            return {"id": nid, "kind": "tool", "name": label, "tool": {"kind": "uc_function", "ref": ""}, "input": "{}"}
        return {"id": nid, "kind": "code", "lang": "python", "name": label, "code": f"result = {ast.unparse(fn)}"[:8000]}
    fname = fn.id if isinstance(fn, ast.Name) else None
    f = functions.get(fname or "")
    if f is None:
        notes.append(f"{name}: 함수 본문을 찾지 못해 빈 코드 노드로 두었습니다")
        return {"id": nid, "kind": "code", "lang": "python", "name": label, "code": "result = None  # TODO"}
    body = f["src"]
    if "interrupt(" in body:
        return {"id": nid, "kind": "approval", "name": label, "message": "{{input}}"}
    if re.search(r"ChatDatabricks|ChatOpenAI|ChatAnthropic|\.bind_tools\(|create_agent\(|create_react_agent\(|llm\.invoke|model\.invoke", body):
        strings = [n.value for n in ast.walk(f["node"]) if isinstance(n, ast.Constant) and isinstance(n.value, str)
                   and len(n.value) > 20]
        instr = f["doc"] or (strings[0] if strings else "")
        return {"id": nid, "kind": "llm", "name": label, "input": "{{input}}", "instructions": instr[:8000]}
    if "genie" in body.lower():
        notes.append(f"{name}: Genie 를 부르는 노드 — 맡길 Genie 에이전트를 고르세요")
        return {"id": nid, "kind": "agent", "name": label, "target": {"source": "genie", "ref": "", "name": ""},
                "input": "{{input}}"}
    code = f"# 가져온 함수 {fname}\n{textwrap.dedent(body)}\n\nresult = {fname}(state)"
    return {"id": nid, "kind": "code", "lang": "python", "name": label, "code": code[:8000]}


def validate_import(raw: dict) -> Workflow:
    return Workflow.model_validate(raw)
