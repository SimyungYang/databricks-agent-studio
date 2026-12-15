"""A2A · MCP 공개 게이트웨이 + harness.a2a 클라이언트 — 순수 함수 · 가짜 런타임으로 프로토콜 왕복 검사."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from harness import a2a as A

AID = str(uuid.UUID(int=7))


# ── harness.a2a pure ──────────────────────────────────────────────────────────────────────
def test_card_has_required_fields_and_legacy_shape():
    c = A.build_card(name="규정 비서", description="사내 규정 답변", url="https://s/api/a2a/agents/x", version="1.2.0",
                     skills=[{"name": "ask", "examples": ["출장비?"]}], host="ws.cloud.databricks.com",
                     rest_url="https://s/api/a2a/agents/x")
    for k in ("name", "description", "supportedInterfaces", "version", "capabilities", "defaultInputModes",
              "defaultOutputModes", "skills"):
        assert c[k], k
    assert c["supportedInterfaces"][0] == {"url": "https://s/api/a2a/agents/x", "protocolBinding": "JSONRPC",
                                           "protocolVersion": "1.0"}
    assert c["skills"][0]["tags"] == [] and c["skills"][0]["examples"] == ["출장비?"]
    oauth = c["securitySchemes"]["databricks_oauth"]["oauth2SecurityScheme"]
    assert oauth["flows"]["clientCredentials"]["tokenUrl"] == "https://ws.cloud.databricks.com/oidc/v1/token"
    assert A.card_version(c) == "1.0" and A.pick_interface(c)["binding"] == "JSONRPC"
    old = A.legacy_card(c)
    assert old["url"] == "https://s/api/a2a/agents/x" and old["protocolVersion"] == "0.3.0"
    assert "supportedInterfaces" not in old and A.card_version(old) == "0.3"
    assert A.pick_interface(old)["version"] == "0.3"


def test_card_url_and_interfaces():
    assert A.card_url_of("https://a.b/") == "https://a.b/.well-known/agent-card.json"
    assert A.card_url_of("https://a.b/x/card.json") == "https://a.b/x/card.json"
    rest_only = {"name": "n", "supportedInterfaces": [{"url": "https://r", "protocolBinding": "HTTP+JSON",
                                                         "protocolVersion": "1.0"},
                                                        {"url": "grpc://g", "protocolBinding": "GRPC"}]}
    assert A.pick_interface(rest_only)["binding"] == "HTTP+JSON"
    with pytest.raises(A.A2AError):
        A.pick_interface({"name": "n", "supportedInterfaces": [{"url": "g", "protocolBinding": "GRPC"}]})


def test_states_roles_parts_both_generations():
    assert A.norm_state("completed") == "TASK_STATE_COMPLETED" and A.norm_state("input-required") == "TASK_STATE_INPUT_REQUIRED"
    assert A.norm_state("TASK_STATE_FAILED") == "TASK_STATE_FAILED" and A.norm_state("x") == "TASK_STATE_UNSPECIFIED"
    assert A.legacy_state("TASK_STATE_INPUT_REQUIRED") == "input-required"
    m1 = A.make_message("안녕", data={"k": 1}, context_id="c")
    assert m1["role"] == "ROLE_USER" and m1["parts"] == [{"text": "안녕"}, {"data": {"k": 1}}] and "kind" not in m1
    m0 = A.make_message("안녕", version="0.3")
    assert m0["role"] == "user" and m0["kind"] == "message" and m0["parts"] == [{"kind": "text", "text": "안녕"}]
    for m in (m1, m0):
        p = A.parse_incoming({"message": m})
        assert p["text"] == "안녕"
    assert A.parse_incoming({"message": m1})["data"] == {"k": 1}
    with pytest.raises(A.A2AError) as e:
        A.parse_incoming({"message": {"parts": [{"url": "https://f", "mediaType": "image/png"}]}})
    assert e.value.code == A.CONTENT_TYPE_NOT_SUPPORTED
    with pytest.raises(A.A2AError):
        A.parse_incoming({})


def test_parse_send_result_variants_and_output():
    t1 = A.task_json("t", "c", "TASK_STATE_COMPLETED", text="답")
    r = A.parse_send_result(A.send_result(t1))
    assert (r.state, r.text, r.task_id, r.context_id) == ("TASK_STATE_COMPLETED", "답", "t", "c")
    t0 = A.task_json("t", "c", "completed", text="답", version="0.3")
    assert t0["kind"] == "task" and t0["status"]["state"] == "completed"
    assert A.parse_send_result(A.send_result(t0, "0.3")).text == "답"
    msg = {"kind": "message", "role": "agent", "messageId": "m", "parts": [{"kind": "text", "text": "바로 답"}]}
    assert A.parse_send_result(msg).text == "바로 답"
    assert A.parse_send_result({"message": {"role": "ROLE_AGENT", "parts": [{"text": "x"}]}}).text == "x"
    data_only = {"task": {"id": "t", "contextId": "c", "status": {"state": "TASK_STATE_COMPLETED"},
                          "artifacts": [{"artifactId": "a", "parts": [{"data": {"rows": 3}}]}]}}
    res = A.parse_send_result(data_only)
    assert res.text == "" and json.loads(res.output) == {"rows": 3}
    ir = A.task_json("t", "c", "TASK_STATE_INPUT_REQUIRED", status_text="승인?", status_data={"interrupt": {"id": "i"}})
    r2 = A.parse_task(ir)
    assert r2.needs_input and r2.status_text == "승인?" and r2.status_data == [{"interrupt": {"id": "i"}}]
    assert r2.as_dict()["state_label"] == "사람 입력 대기"


def test_stream_accumulator_appends_chunks():
    acc = A.StreamAccumulator()
    acc.feed(A.stream_event("task", A.task_json("t", "c", "TASK_STATE_SUBMITTED")))
    acc.feed(A.artifact_update("t", "c", "안", artifact_id="a", append=False, last_chunk=False))
    acc.feed(A.artifact_update("t", "c", "녕", artifact_id="a", append=True, last_chunk=False))
    ev = acc.feed(A.status_update("t", "c", "TASK_STATE_COMPLETED", final=True))
    assert ev["state"] == "TASK_STATE_COMPLETED"
    r = acc.result()
    assert r.text == "안녕" and r.task_id == "t"
    acc0 = A.StreamAccumulator()  # 0.3 inline kind
    acc0.feed(A.artifact_update("t", "c", "a", artifact_id="x", append=False, last_chunk=True, version="0.3"))
    acc0.feed(A.status_update("t", "c", "completed", final=True, version="0.3"))
    assert acc0.result().text == "a" and acc0.result().state == "TASK_STATE_COMPLETED"


def _legacy_server():
    """A 0.3 JSON-RPC agent (message/send · kind parts · lowercase states)."""
    card = {"name": "old", "description": "d", "url": "https://old.example/rpc", "protocolVersion": "0.3.0",
            "version": "1", "capabilities": {}, "skills": [], "defaultInputModes": [], "defaultOutputModes": []}
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("agent-card.json"):
            return httpx.Response(200, json=card)
        body = json.loads(req.content)
        seen["method"], seen["auth"] = body["method"], req.headers.get("authorization")
        if body["method"] == "message/send":
            text = body["params"]["message"]["parts"][0]["text"]
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": {
                "kind": "task", "id": "t1", "contextId": "c1", "status": {"state": "completed"},
                "artifacts": [{"artifactId": "a", "parts": [{"kind": "text", "text": f"echo {text}"}]}]}})
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                                         "error": {"code": -32001, "message": "nope"}})

    return httpx.MockTransport(handler), seen


def test_client_speaks_legacy_agent_and_one_call_helper():
    tr, seen = _legacy_server()
    c = A.A2AClient("https://old.example", token="tok", transport=tr)
    r = c.send("hi")
    assert r.text == "echo hi" and r.state == "TASK_STATE_COMPLETED" and seen == {"method": "message/send",
                                                                                   "auth": "Bearer tok"}
    with pytest.raises(A.A2AError) as e:
        c.get_task("zz")
    assert e.value.code == -32001


def test_uc_connection_transport_strips_auth_and_uses_path():
    calls = {}

    class FakeServing:
        def http_request(self, **kw):
            calls.update(kw)
            body = {"jsonrpc": "2.0", "id": 1, "result": {"task": A.task_json("t", "c", "TASK_STATE_COMPLETED", text="ok")}}
            return SimpleNamespace(contents=__import__("io").BytesIO(json.dumps(body).encode()))

    http = A.uc_connection_http(SimpleNamespace(serving_endpoints=FakeServing()), "conn_a")
    card = {"name": "x", "supportedInterfaces": [{"url": "https://h.example/a2a/rpc", "protocolBinding": "JSONRPC",
                                                   "protocolVersion": "1.0"}]}
    r = A.a2a_call("https://h.example", "질문", card=card, http=http, auth="secret")
    assert r["text"] == "ok" and calls["connection_name"] == "conn_a" and calls["path"] == "/a2a/rpc"
    assert "authorization" not in calls["headers"].lower() and json.loads(calls["json"])["method"] == "SendMessage"


def test_a2a_tool_requires_https_and_wraps_errors(monkeypatch):
    with pytest.raises(ValueError):
        A.a2a_tool({"id": "x", "agent": "hub://a"})
    t = A.a2a_tool({"id": "weather-bot", "agent": "https://w.example", "description": "날씨"}, token="t")
    assert t.name == "a2a_weather_bot" and t.description == "날씨"


# ── gateway (FastAPI) with a fake runtime turn ───────────────────────────────────────────
@pytest.fixture()
def gw(monkeypatch):
    from backend.deps import ctx
    from backend.modules import a2a as G

    monkeypatch.setenv("DATABRICKS_HOST", "https://ws.cloud.databricks.com")
    monkeypatch.delenv("AS_SHELL_URL", raising=False)
    monkeypatch.delenv("DATABRICKS_APP_URL", raising=False)
    G.TASKS._d.clear()
    agent = {"id": AID, "name": "regs-helper", "display_name": "규정 비서", "description": "사내 규정 답변",
             "project_key": "demo", "template_id": None}
    ver = {"id": "v1", "semver": "1.0.0", "compiled": {}, "spec": {"metadata": {"example_questions": ["출장비?"]},
                                                                    "spec": {"skills": [{"ref": "c.s.cite"}]}}}
    calls: list[dict] = []

    async def fake_resolve(x, agent_id):
        if agent_id != AID:
            from backend.errors import Problem

            raise Problem(403, "AGENT_ACCESS_DENIED", "이 에이전트를 쓸 권한이 없습니다")
        return agent, ver, {"allowed_groups": ["g"]}

    async def fake_run_turn(x, agent_id, text, *, session_id=None, resume=None, channel="a2a", ava=None):
        calls.append({"text": text, "session_id": session_id, "resume": resume})
        tid = str(uuid.uuid4())
        sid = session_id or "ctx-1"
        yield "start", {"task_id": tid, "context_id": sid}
        if "결재" in text and resume is None:
            pending = {"id": "i1", "value": {"action_requests": [{"name": "send_mail"}, {"name": "x"}]}}
            yield "interrupt", pending
            d = {"task_id": tid, "context_id": sid, "status": "interrupted", "text": "", "trace_id": "tr-1",
                 "interrupt": pending, "error": None}
        else:
            for ch in ("답", "변"):
                yield "delta", {"text": ch}
            d = {"task_id": tid, "context_id": sid, "status": "completed", "text": "답변", "trace_id": "tr-2",
                 "interrupt": None, "error": None}
        G.TASKS.put(tid, {"agent_id": agent_id, "email": x.email, "context_id": sid, "status": d["status"],
                          "text": d["text"], "interrupt": d["interrupt"], "trace_id": d["trace_id"]})
        yield "done", d

    monkeypatch.setattr(G, "resolve_agent", fake_resolve)
    monkeypatch.setattr(G, "run_turn", fake_run_turn)
    monkeypatch.setattr(G, "get_state", lambda: SimpleNamespace(templates={}, skills_catalog=[
        {"ref": "c.s.cite", "description": "출처를 붙인다"}]))
    from backend.errors import Problem, problem_handler

    app = FastAPI()
    app.include_router(G.router)
    app.add_exception_handler(Problem, problem_handler)
    caller = SimpleNamespace(email="u@x.com", user_token="tok")
    app.dependency_overrides[ctx] = lambda: SimpleNamespace(caller=caller, groups=frozenset({"g"}), is_admin=False,
                                                            email="u@x.com")
    return SimpleNamespace(client=TestClient(app, base_url="https://shell.example"), app=app, calls=calls, G=G)


def _rpc(c, method, params, headers=None, path=f"/api/a2a/agents/{AID}"):
    return c.post(path, json={"jsonrpc": "2.0", "id": 9, "method": method, "params": params}, headers=headers or {})


def test_gateway_card(gw):
    r = gw.client.get(f"/api/a2a/agents/{AID}/.well-known/agent-card.json")
    assert r.status_code == 200
    c = r.json()
    assert c["name"] == "규정 비서" and c["version"] == "1.0.0"
    assert c["supportedInterfaces"][0]["url"] == f"https://shell.example/api/a2a/agents/{AID}"
    assert [s["id"] for s in c["skills"]] == ["ask", "skill-cite"] and c["skills"][0]["examples"] == ["출장비?"]
    assert c["skills"][1]["description"] == "출처를 붙인다"
    old = gw.client.get(f"/api/a2a/agents/{AID}/.well-known/agent-card.json?version=0.3").json()
    assert old["url"].endswith(AID) and old["protocolVersion"] == "0.3.0"
    assert gw.client.get(f"/api/a2a/agents/{uuid.UUID(int=8)}/.well-known/agent-card.json").status_code == 403


def test_gateway_send_get_list_cancel_v1(gw):
    m = A.make_message("출장비 규정?")
    r = _rpc(gw.client, "SendMessage", {"message": m}, {"A2A-Version": "1.0"}).json()
    t = r["result"]["task"]
    assert t["status"]["state"] == "TASK_STATE_COMPLETED" and t["artifacts"][0]["parts"] == [{"text": "답변"}]
    assert t["metadata"]["trace_id"] == "tr-2"
    g = _rpc(gw.client, "GetTask", {"id": t["id"]}).json()["result"]
    assert g["id"] == t["id"] and g["artifacts"][0]["parts"][0]["text"] == "답변"
    c = _rpc(gw.client, "CancelTask", {"id": t["id"]}).json()
    assert c["error"]["code"] == A.TASK_NOT_CANCELABLE
    nf = _rpc(gw.client, "GetTask", {"id": "nope"}).json()
    assert nf["error"]["code"] == A.TASK_NOT_FOUND
    assert _rpc(gw.client, "Nope", {}).json()["error"]["code"] == A.METHOD_NOT_FOUND
    bad = gw.client.post(f"/api/a2a/agents/{AID}", content=b"{", headers={"content-type": "application/json"}).json()
    assert bad["error"]["code"] == A.PARSE_ERROR
    denied = _rpc(gw.client, "SendMessage", {"message": m}, path=f"/api/a2a/agents/{uuid.UUID(int=8)}").json()
    assert denied["error"]["data"]["code"] == "AGENT_ACCESS_DENIED"


def test_gateway_legacy_method_names(gw):
    r = _rpc(gw.client, "message/send", {"message": A.make_message("hi", version="0.3")}).json()["result"]
    assert r["kind"] == "task" and r["status"]["state"] == "completed"
    assert r["artifacts"][0]["parts"] == [{"kind": "text", "text": "답변"}]


def test_gateway_input_required_then_resume(gw):
    r = _rpc(gw.client, "SendMessage", {"message": A.make_message("결재 메일 보내줘", context_id="ctx-9")}).json()
    t = r["result"]["task"]
    assert t["status"]["state"] == "TASK_STATE_INPUT_REQUIRED" and t["contextId"] == "ctx-9"
    assert t["status"]["message"]["parts"][1]["data"]["interrupt"]["id"] == "i1"
    # wrong follow-up (no decision) is rejected with guidance
    e = _rpc(gw.client, "SendMessage", {"message": A.make_message("음", task_id=t["id"])}).json()
    assert e["error"]["code"] == A.INVALID_PARAMS
    ok = _rpc(gw.client, "SendMessage", {"message": A.make_message("approve", task_id=t["id"])}).json()
    assert ok["result"]["task"]["status"]["state"] == "TASK_STATE_COMPLETED"
    last = gw.calls[-1]
    assert last["session_id"] == "ctx-9" and last["resume"] == {"decisions": [{"type": "approve"}] * 2}
    again = _rpc(gw.client, "SendMessage", {"message": A.make_message("approve", task_id=ok["result"]["task"]["id"])}).json()
    assert again["error"]["code"] == A.UNSUPPORTED_OPERATION


def test_gateway_streaming_sse_jsonrpc_and_rest(gw):
    with gw.client.stream("POST", f"/api/a2a/agents/{AID}", json={
            "jsonrpc": "2.0", "id": 3, "method": "SendStreamingMessage", "params": {"message": A.make_message("q")}}) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(d) for d in A.iter_sse_data(r.iter_lines())]
    assert all(e["id"] == 3 for e in events)
    acc = A.StreamAccumulator()
    kinds = [acc.feed(e["result"])["type"] for e in events]
    assert kinds[0] == "task" and kinds[-1] == "status" and "artifact" in kinds
    assert acc.result().text == "답변" and acc.result().state == "TASK_STATE_COMPLETED"
    with gw.client.stream("POST", f"/api/a2a/agents/{AID}/message:stream", json={"message": A.make_message("q")}) as r:
        rest = [json.loads(d) for d in A.iter_sse_data(r.iter_lines())]
    assert "task" in rest[0] and rest[-1]["statusUpdate"]["status"]["state"] == "TASK_STATE_COMPLETED"


def test_gateway_rest_binding(gw):
    r = gw.client.post(f"/api/a2a/agents/{AID}/message:send", json={"message": A.make_message("q")}).json()
    tid = r["task"]["id"]
    assert gw.client.get(f"/api/a2a/agents/{AID}/tasks/{tid}").json()["id"] == tid
    c = gw.client.post(f"/api/a2a/agents/{AID}/tasks/{tid}:cancel")
    assert c.status_code == 400 and c.json()["error"]["code"] == A.TASK_NOT_CANCELABLE
    assert gw.client.get(f"/api/a2a/agents/{AID}/tasks/zz").status_code == 404


def test_harness_client_round_trip_against_gateway(gw):
    """harness.a2a client ↔ shell gateway: card → SendMessage, and the stream path over ASGI."""
    def http(method, url, body, headers):
        r = gw.client.request(method, url, json=body, headers=headers)
        return r.status_code, r.content

    c = A.A2AClient(f"https://shell.example/api/a2a/agents/{AID}", token="t", http=http)
    assert c.card()["name"] == "규정 비서"
    r = c.send("안녕")
    assert r.text == "답변" and r.state == "TASK_STATE_COMPLETED"

    async def go():
        ac = A.A2AClient(f"https://shell.example/api/a2a/agents/{AID}", card=c.card(), token="t",
                         async_transport=httpx.ASGITransport(app=gw.app))
        evs = [e async for e in ac.astream("안녕")]
        return evs

    import asyncio

    evs = asyncio.run(go())
    assert evs[-1]["type"] == "result" and evs[-1]["result"].text == "답변"


def test_mcp_server(gw):
    p = f"/api/a2a/agents/{AID}/mcp"
    init = gw.client.post(p, json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                                              "clientInfo": {"name": "t", "version": "1"}}}).json()
    assert init["result"]["protocolVersion"] == "2025-06-18" and "tools" in init["result"]["capabilities"]
    assert gw.client.post(p, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
    tools = gw.client.post(p, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}).json()["result"]["tools"]
    assert [t["name"] for t in tools] == ["ask_regs_helper"]
    out = gw.client.post(p, json={"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                  "params": {"name": "ask_regs_helper", "arguments": {"question": "출장비?"}}}).json()
    assert out["result"]["content"][0]["text"] == "답변" and out["result"]["isError"] is False
    sc = out["result"]["structuredContent"]
    assert sc["state"] == "TASK_STATE_COMPLETED" and sc["trace_id"] == "tr-2"
    ir = gw.client.post(p, json={"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                 "params": {"name": "ask_regs_helper", "arguments": {"question": "결재 해줘"}}}).json()
    assert ir["result"]["structuredContent"]["interrupt"]["id"] == "i1"
    rs = gw.client.post(p, json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {
        "name": "ask_regs_helper", "arguments": {"session_id": ir["result"]["structuredContent"]["session_id"],
                                                 "decisions": [{"type": "approve"}]}}}).json()
    assert rs["result"]["content"][0]["text"] == "답변" and gw.calls[-1]["resume"] == {"decisions": [{"type": "approve"}]}
    unk = gw.client.post(p, json={"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "x"}}).json()
    assert unk["error"]["code"] == A.INVALID_PARAMS
    assert gw.client.get(p).status_code == 405


def test_pure_helpers():
    from backend.modules import a2a as G

    assert G.slug("Weather Bot!") == "weather_bot" and G.slug("9x") == "a_9x"
    c = G.mark_comment("날씨 에이전트", card="https://w/.well-known/agent-card.json", auth="none", agent="")
    m = G.parse_mark(c)
    assert m["description"] == "날씨 에이전트" and m["auth"] == "none" and m["card"].endswith("agent-card.json")
    assert "agent" not in m and G.parse_mark("plain")["description"] == "plain"
    assert G.decisions_from("승인", None) == {"decisions": [{"type": "approve"}]}
    assert G.decisions_from("reject: 안됨", None)["decisions"][0]["type"] == "reject"
    assert G.decisions_from("x", {"decisions": [{"type": "approve"}]}) == {"decisions": [{"type": "approve"}]}
    assert G.decisions_from("음", None) is None
    assert G.task_state_of("interrupted") == "TASK_STATE_INPUT_REQUIRED" and G.task_state_of("failed") == "TASK_STATE_FAILED"
    v = G.svc_view({"name": "agent-services/c.s.weather", "comment": c,
                    "config": {"source_connection": {"name": "connections/s_a2a_weather"}, "base_path": "/rpc"}},
                   {"options": {"host": "https://w.example"}})
    assert v["id"] == "uc:c.s.weather" and v["connection"] == "s_a2a_weather" and v["auth"] == "none"
    v2 = G.svc_view({"name": "c.s.x", "comment": "", "config": {"base_path": "/api/a2a/agents/1"}},
                    {"options": {"host": "https://shell-1.aws.databricksapps.com"}})
    assert v2["auth"] == "databricks" and v2["card_url"] == "https://shell-1.aws.databricksapps.com/api/a2a/agents/1/.well-known/agent-card.json"


def test_connection_body_keeps_secrets_in_uc_only():
    from backend.errors import Problem
    from backend.modules import a2a as G

    b = G.ExternalIn(card_url="https://w.example/.well-known/agent-card.json", auth="bearer", bearer_token="s3")
    body = G.connection_body_for("n", "https://w.example:8443/a2a", b, "c")
    assert body["options"] == {"host": "https://w.example", "port": "8443", "base_path": "/a2a", "bearer_token": "s3"}
    assert G.connection_body_for("n", "https://w.example/", G.ExternalIn(card_url="https://w.example"), "c")[
        "options"]["bearer_token"] == "none"
    with pytest.raises(Problem):
        G.connection_body_for("n", "https://w", G.ExternalIn(card_url="https://w", auth="oauth_m2m"), "c")
    assert "s3" not in repr(b)


def test_registry_merges_sources_and_isolates_failures(gw, monkeypatch):
    G = gw.G

    async def agents(x, base):
        return [{"kind": "agent", "id": AID, "name": "regs-helper", "display_name": "규정 비서", "description": "규정",
                 "source": "hub", "provider": "demo", "access": "ok"}]

    async def a2a(x):
        return [{"kind": "a2a", "id": "uc:c.s.w", "name": "w", "display_name": "날씨", "description": "날씨 예보",
                 "source": "uc_agent_service", "internal_agent": AID}]

    async def mcp(x):
        raise RuntimeError("scope")

    async def skills(x):
        return [{"kind": "skill", "id": "skill:c.s.cite", "name": "cite", "display_name": "cite", "description": "출처 규정"}]

    for n, f in (("_reg_agents", agents), ("_reg_a2a", a2a), ("_reg_mcp", mcp), ("_reg_skills", skills)):
        monkeypatch.setattr(G, n, f)
    r = gw.client.get("/api/a2a/registry").json()
    assert r["counts"] == {"agent": 1, "a2a": 1, "mcp": 0, "skill": 1}
    assert next(s for s in r["sources"] if s["kind"] == "mcp")["ok"] is False
    assert next(i for i in r["items"] if i["kind"] == "agent")["a2a_published"] is True
    r2 = gw.client.get("/api/a2a/registry", params={"q": "규정", "kinds": "agent,skill"}).json()
    assert {i["kind"] for i in r2["items"]} == {"agent", "skill"}


def test_call_routes_hub_and_external(gw, monkeypatch):
    G = gw.G
    r = gw.client.post("/api/a2a/call", json={"agent": f"hub://{AID}", "message": "q"}).json()
    assert r["text"] == "답변" and r["state"] == "TASK_STATE_COMPLETED" and r["agent"] == AID

    async def items(x):
        return [{"id": "uc:c.s.w", "source": "uc_agent_service", "auth": "none", "connection": "s_a2a_w",
                 "card_url": "https://w.example/.well-known/agent-card.json"}], []

    seen = {}

    async def card(url, token=None, *, fresh=False):
        return {"name": "w", "supportedInterfaces": [{"url": "https://w.example/rpc", "protocolBinding": "JSONRPC"}]}

    def fake_call(target, message, **kw):
        seen.update(kw, target=target)
        return A.parse_task(A.task_json("t", "c", "TASK_STATE_COMPLETED", text="맑음")).as_dict()

    async def no_audit(*a, **k):
        return None

    monkeypatch.setattr(G, "external_items", items)
    monkeypatch.setattr(G, "read_card", card)
    monkeypatch.setattr(G.A, "a2a_call", fake_call)
    monkeypatch.setattr(G.audit, "record", no_audit)

    class _Eng:
        def begin(self):
            class _C:
                async def __aenter__(s):
                    return None

                async def __aexit__(s, *a):
                    return False
            return _C()

    monkeypatch.setattr(G, "get_state", lambda: SimpleNamespace(engine=_Eng(), templates={}, skills_catalog=[]))
    r = gw.client.post("/api/a2a/call", json={"agent": "uc:c.s.w", "message": "날씨?"}).json()
    assert r["text"] == "맑음" and seen["auth"] is None and seen["card"]["name"] == "w"
    assert gw.client.post("/api/a2a/call", json={"agent": "https://evil.example", "message": "x"}).status_code == 403
    assert gw.client.post("/api/a2a/call", json={"agent": "ftp://x", "message": "x"}).status_code == 400
