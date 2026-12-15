"""플레이그라운드 on the REAL workspace: dev-slice Lakebase + the caller's own token (Unity Gateway · MCP).

  AS_PLAYGROUND_LIVE=1 DATABRICKS_CONFIG_PROFILE=<your-profile> \
    .venv311/bin/python -m pytest apps/shell/tests/test_playground_live.py -s

Covers: models (tier allow-list) · sources · tools/list · one MCP tool call (UC function MCP python_exec) ·
two models side by side · snippets · "에이전트로 저장" → builder draft · Agent Bricks CLI zip · trace.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import time
import uuid
import zipfile

import pytest

from test_api_flow import ADMIN, call, env  # noqa: F401  (shared fixture)
from test_ui_v2_flow import _active_project, sse_events

pytestmark = pytest.mark.skipif(os.environ.get("AS_PLAYGROUND_LIVE") != "1" or not os.environ.get("DATABRICKS_CONFIG_PROFILE"),
                                reason="live: set AS_PLAYGROUND_LIVE=1 and DATABRICKS_CONFIG_PROFILE")

FN_PATH = "/api/2.0/mcp/functions/system/ai"


def _token() -> str:
    out = subprocess.check_output(["databricks", "auth", "token", "-p",
                                   os.environ["DATABRICKS_CONFIG_PROFILE"]])
    return json.loads(out)["access_token"]


async def test_playground_live(env):
    tok = _token()
    hdr = {"X-Forwarded-Access-Token": tok}
    key = f"pg-{uuid.uuid4().hex[:6]}"
    await _active_project(env, key)

    async def c(method, path, **kw):
        return await call(env, method, path, email=ADMIN, headers=hdr, **kw)

    # models — project service first, tier models after, with params · badges
    r = await c("GET", f"/api/playground/models?project={key}")
    assert r.status_code == 200, r.text
    models = r.json()["items"]
    names = [m["name"] for m in models]
    assert models[0]["kind"] == "project" and "system.ai.claude-haiku-5-5" in names, names
    haiku = next(m for m in models if m["name"] == "system.ai.claude-haiku-5-5")
    assert haiku["capabilities"].get("function_calling") and haiku["speed"] == "빠름"
    locked = [m for m in models if m["locked"]]
    print("models:", len(models), "locked:", len(locked), [(m["label"], m["provider"], m["cost"], m["context_tokens"])
                                                          for m in models[:6]])
    assert len(models) > 20 and locked and all(m["lock_reason"] and m["request_url"] for m in locked)
    assert not any("embed" in m["name"] or "gte-" in m["name"] for m in models)
    assert haiku["provider"] == "Anthropic" and sum(1 for m in models if m["context_tokens"]) >= 5

    # sources — managed MCP · functions · genie · search … (each group independent)
    t0 = time.monotonic()
    r = await c("GET", f"/api/playground/sources?project={key}")
    groups = {g["kind"]: g for g in r.json()["groups"]}
    print("sources:", {k: (len(g["items"]), g["error"]) for k, g in groups.items()}, f"{time.monotonic() - t0:.1f}s")
    assert any(i["id"] == "system.ai.web_search" for i in groups["managed"]["items"])
    assert any(i["path"] == FN_PATH for i in groups["functions"]["items"])

    r = await c("GET", f"/api/playground/tools?path={FN_PATH}")
    tools = r.json()["tools"]
    assert any(t["name"] == "system__ai__python_exec" and t["selectable"] for t in tools), r.text

    # one MCP tool call through the loop
    body = {"project_key": key, "model": "system.ai.claude-haiku-5-5", "system": "계산은 반드시 코드 실행 도구로 확인하고 숫자만 답합니다.",
            "messages": [{"role": "user", "content": "1234 * 5678 을 계산해 줘"}], "max_tokens": 400,
            "tools": [{"path": FN_PATH, "label": "기본 함수", "tools": ["system__ai__python_exec"]}], "session_id": "pg-live"}
    r = await c("POST", "/api/playground/chat", json=body)
    ev = sse_events(r.text)
    kinds = [k for k, _ in ev]
    print("tool turn:", kinds)
    assert "tool_call" in kinds and "tool_result" in kinds and "done" in kinds, r.text[:800]
    res = next(d for k, d in ev if k == "tool_result")
    assert res["ok"] and "7006652" in res["text"], res
    text = "".join(d["content"] for k, d in ev if k == "delta")
    assert "7006652" in text.replace(",", ""), text
    done = next(d for k, d in ev if k == "done")
    assert done["usage"]["total_tokens"] > 0 and done["cost"] is not None
    trace = next((d for k, d in ev if k == "trace"), None)
    print("trace:", trace)

    # two models side by side — same question, answer · time · tokens · cost
    q = {"messages": [{"role": "user", "content": "한 문장으로 Databricks 를 소개해 줘"}], "max_tokens": 200}
    r1, r2 = await asyncio.gather(
        c("POST", "/api/playground/chat", json={"project_key": key, "model": "system.ai.claude-haiku-5-5", **q}),
        c("POST", "/api/playground/chat", json={"project_key": key, "model": "system.ai.gpt-5-5", **q}))
    for r in (r1, r2):
        ev = sse_events(r.text)
        d = next(x for k, x in ev if k == "done")
        ans = "".join(x["content"] for k, x in ev if k == "delta")
        print("compare:", d["latency_ms"], d["usage"], d["cost"], ans[:60])
        assert ans and d["latency_ms"] > 0

    # 모델 not allowed → 400
    r = await c("POST", "/api/playground/chat", json={"project_key": key, "model": locked[0]["name"], **q})
    assert r.status_code == 403 and r.json()["code"] == "MODEL_NOT_ALLOWED" and r.json()["request_url"]

    # 코드 받기 — snippets · agent · cli
    cfg = {"project_key": key, "model": "system.ai.claude-haiku-5-5", "system": body["system"], "question": "1234 * 5678",
           "max_tokens": 400, "tools": body["tools"]}
    r = await c("POST", "/api/playground/export", json={**cfg, "target": "snippets"})
    sn = r.json()["snippets"]
    assert "ai_query(" in sn["sql"] and "Bearer $DATABRICKS_TOKEN" in sn["curl"] and tok not in json.dumps(sn)
    r = await c("POST", "/api/playground/export", json={**cfg, "target": "agent", "display_name": "계산 도우미"})
    assert r.status_code == 201, r.text
    saved = r.json()
    a = (await c("GET", f"/api/builder/agents/{saved['agent_id']}")).json()
    spec = a["agent"]["draft_spec"]["spec"]
    print("saved agent:", saved["name"], saved["notes"], [t["id"] for t in spec["tools"]], a["validation"]["ok"])
    assert spec["instructions"]["text"] == body["system"] and spec["tools"][0]["function"] == "system.ai.python_exec"
    assert saved["open"] == f"/agents/{saved['agent_id']}/build"
    r = await c("POST", "/api/playground/export", json={**cfg, "target": "cli", "framework": "langgraph"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    print("cli zip:", names)
    assert names


async def test_playground_workspace_live(env):
    """세션 작업 공간: Sandbox 에서 코드 → 볼륨 세션 폴더에 파일 → 목록 · 내려받기 → 끝내기."""
    tok = _token()
    hdr = {"X-Forwarded-Access-Token": tok}
    key = "zz-test"  # a real project schema (agt_zz_test · knowledge volume) — must exist in the dev DB

    async def c(method, path, **kw):
        return await call(env, method, path, email="me@example.com", headers=hdr, **kw)

    me = (await c("GET", "/api/core/me")).json()
    if not any(p["key"] == key for p in me["projects"]):
        pytest.skip("zz-test project not in this DB")
    sid = f"pgws-{uuid.uuid4().hex[:8]}"
    body = {"project_key": key, "model": "system.ai.claude-haiku-5-5", "workspace": True, "session_id": sid,
            "system": "파일은 반드시 작업 공간 도구로 만듭니다.", "max_tokens": 800,
            "messages": [{"role": "user", "content": "1부터 5까지 숫자와 제곱을 sq.csv 로 만들고 파일 목록을 보여 줘"}]}
    t0 = time.monotonic()
    r = await c("POST", "/api/playground/chat", json=body)
    ev = sse_events(r.text)
    print("workspace turn:", [k for k, _ in ev], f"{time.monotonic() - t0:.1f}s")
    assert ev[0] == ("workspace", {"session_id": sid})
    results = [d for k, d in ev if k == "tool_result"]
    assert results and all(d.get("workspace") for d in results), r.text[:600]
    r = await c("GET", f"/api/playground/workspace?project={key}&session={sid}")
    w = r.json()
    print("workspace:", w["state"], w["runs"], [f["path"] for f in w["files"]])
    assert r.status_code == 200 and any(f["path"].endswith("sq.csv") for f in w["files"])
    path = next(f["path"] for f in w["files"] if f["path"].endswith("sq.csv"))
    r = await c("GET", f"/api/playground/workspace/file?project={key}&session={sid}&path={path}")
    assert r.status_code == 200 and b"25" in r.content, r.text[:200]
    assert (await c("GET", f"/api/playground/workspace/file?project={key}&session={sid}&path=../x")).status_code == 400
    r = await c("POST", "/api/playground/workspace/end", json={"project_key": key, "session_id": sid})
    assert r.json() == {"state": "ended"}
