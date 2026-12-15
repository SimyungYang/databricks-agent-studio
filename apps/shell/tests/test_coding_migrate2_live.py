"""T190K2 — 기존 코드 옮기기 실측 (로컬 셸 + 실제 워크스페이스, 시험 과제 zz-test).

    DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python apps/shell/tests/e2e/local_server.py --port 8762 --ui none
    AS_IT_K2=1 AS_K2_API=http://127.0.0.1:8762 .venv311/bin/python -m pytest apps/shell/tests/test_coding_migrate2_live.py -s -p no:cacheprovider

흐름: 찾기 → 계획(도구 교체 후보 · 평가 파일) → 옮기기(웹 검색 → system.ai.web_search) → 저장 → zip → Git 상태
→ 시험 실행(서버리스, 몇 분) → 초안 등록(C 저장 API) → 평가 세트(F 데이터셋 API).
만드는 것: 워크스페이스 폴더 /Users/<나>/zz-t190k2-migrated/<에이전트>(-n) · 실험 <폴더>-traces · dev-slice 초안 에이전트.
"""

from __future__ import annotations

import io
import json
import os
import time
import urllib.error
import urllib.request
import zipfile

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_K2") != "1", reason="live — AS_IT_K2=1 + 로컬 셸")
API = os.environ.get("AS_K2_API", "http://127.0.0.1:8762")
SRC = os.environ.get("AS_K2_SRC", "/Workspace/Users/me@example.com/zz-t190k-migrate-src")
GIT = os.environ.get("AS_K2_GIT", "/Workspace/Users/me@example.com/zz-t190k2-git/agents")
OUT = "/Workspace/Users/me@example.com/zz-t190k2-migrated"


def call(m: str, p: str, body=None):
    req = urllib.request.Request(API + p, method=m, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as r:
            raw = r.read()
            return r.status, json.loads(raw) if "json" in r.headers.get("content-type", "") else raw
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def log(*a):
    print("[k2]", *a, flush=True)


def test_git_folder_detected_and_pr_needs_git_connection():
    st, sc = call("POST", "/api/coding/migrate/scan", {"project_key": "zz-test", "source": "workspace", "path": GIT})
    assert st == 200 and len(sc["agents"]) == 2
    # Git 상태는 옮긴 뒤 작업 단위로 봄 — 가장 작은 에이전트 하나만 옮김
    faq = next(a for a in sc["agents"] if a["name"] == "faq_bot")
    st, r = call("POST", "/api/coding/migrate/convert", {"scan_id": sc["scan_id"], "agent_ids": [faq["id"]]})
    assert st == 202
    tid = r["task_id"]
    for _ in range(90):
        st, t = call("GET", f"/api/coding/migrate/tasks/{tid}")
        if t["state"] == "done":
            break
        time.sleep(2)
    st, g = call("GET", f"/api/coding/migrate/tasks/{tid}/git")
    log("git", json.dumps(g, ensure_ascii=False))
    assert st == 200 and g["repo"]["provider"] == "gitHub" and g["repo"]["path"].endswith("zz-t190k2-git")
    if not g["credentials"]:
        assert not g["can_pr"] and "Git 연결" in g["reason"]
        st, e = call("POST", f"/api/coding/migrate/tasks/{tid}/git", {})
        assert st == 409 and e["code"] == "MIGRATE_NO_GIT"


def test_migrate_flow_end_to_end():
    t0 = time.time()
    st, sc = call("POST", "/api/coding/migrate/scan", {"project_key": "zz-test", "source": "workspace", "path": SRC})
    assert st == 200, sc
    by = {a["name"]: a for a in sc["agents"]}
    assert set(by) == {"cs_router", "faq_bot"}
    assert {s["slot"] for s in by["cs_router"]["tools_found"]} >= {"google_search", "lookup_order", "refund_policy"}
    assert by["cs_router"]["evals"][0]["rows"] == 3 and by["faq_bot"]["evals"][0]["rows"] == 2
    log("scan", round(time.time() - t0, 1), "s")

    st, pl = call("GET", f"/api/coding/migrate/scans/{sc['scan_id']}/plan")
    assert st == 200 and pl["tools"]["mcp"] > 0
    cs = next(a for a in pl["agents"] if a["name"] == "cs_router")
    gs = next(s for s in cs["slots"] if s["slot"] == "google_search")
    assert gs["suggested"] == "system.ai.web_search" and gs["choice"]["action"] == "replace"
    tools = {a["id"]: [{"slot": s["slot"], **s["choice"],
                        **({"spec": next(o["spec"] for o in s["options"] if o["key"] == s["choice"]["key"])}
                           if s["choice"]["action"] == "replace" else {})} for s in a["slots"]] for a in pl["agents"]}
    log("plan", {a["name"]: [(s["slot"], s["choice"]["action"]) for s in a["slots"]] for a in pl["agents"]})

    st, r = call("POST", "/api/coding/migrate/convert", {"scan_id": sc["scan_id"], "agent_ids": list(tools), "tools": tools})
    assert st == 202
    tid = r["task_id"]
    for _ in range(120):
        st, t = call("GET", f"/api/coding/migrate/tasks/{tid}")
        if t["state"] == "done":
            break
        time.sleep(2)
    items = {i["name"]: i for i in t["items"]}
    log("convert", {n: (i["state"], i.get("seconds"), i.get("error")) for n, i in items.items()})
    if any(i["state"] == "failed" for i in items.values()):  # 실패 다시
        st, _ = call("POST", f"/api/coding/migrate/tasks/{tid}/retry", {})
        assert st == 202
        for _ in range(120):
            st, t = call("GET", f"/api/coding/migrate/tasks/{tid}")
            if t["state"] == "done":
                break
            time.sleep(2)
        items = {i["name"]: i for i in t["items"]}
    assert all(i["state"] == "done" for i in items.values())
    c = items["cs_router"]
    assert "eval/dataset.jsonl" in c["files"] and "smoke_test.py" in c["files"] and c["eval_count"] == 3
    assert "databricks-mcp" in c["files"]["requirements.txt"]
    assert "import" not in c["files"].get("cs_router/__init__.py", "")
    rec = json.loads(c["files"]["eval/dataset.jsonl"].splitlines()[0])
    assert rec["inputs"]["input"][-1]["role"] == "user"

    st, _ = call("POST", f"/api/coding/migrate/tasks/{tid}/review", {"agent_ids": [i["id"] for i in items.values()]})
    assert st == 200  # T190K3 — 바꿀 코드를 확인한 에이전트만 저장 · zip · Git
    st, sv = call("POST", "/api/coding/migrate/save", {"task_id": tid, "folder": OUT})
    assert st == 200 and len(sv["saved"]) == 2
    log("saved", [s["folder"] for s in sv["saved"]])
    st, z = call("GET", f"/api/coding/migrate/tasks/{tid}/zip")
    names = zipfile.ZipFile(io.BytesIO(z)).namelist()
    assert st == 200 and "cs-router/agent.py" in names and "faq-bot/eval/dataset.jsonl" in names
    st, g = call("GET", f"/api/coding/migrate/tasks/{tid}/git")
    assert st == 200 and g["can_pr"] is False and g["repo"] is None and g["guide"]

    st, r = call("POST", f"/api/coding/migrate/tasks/{tid}/test", {})
    assert st == 202, r
    log("test started", [(i["name"], (i.get("test") or {}).get("state"), (i.get("test") or {}).get("questions")) for i in r["items"]])
    t1 = time.time()
    while time.time() - t1 < 1500:
        time.sleep(20)
        st, r = call("GET", f"/api/coding/migrate/tasks/{tid}/test")
        states = {i["name"]: (i.get("test") or {}).get("state") for i in r["items"]}
        if all(s != "running" for s in states.values()):
            break
    for i in r["items"]:
        ts = i.get("test") or {}
        log("test", i["name"], ts.get("state"), ts.get("result"), round(time.time() - t1), "s", ts.get("message", "")[:200],
            ts.get("import_error"), json.dumps(ts.get("results"), ensure_ascii=False)[:800], ts.get("run_url"))
    assert all((i.get("test") or {}).get("state") in ("passed", "failed") for i in r["items"])  # 실행 · 결과 읽기까지

    st, rg = call("POST", f"/api/coding/migrate/tasks/{tid}/register", {"names": {}})
    assert st == 200, rg
    for x in rg["registered"]:
        log("draft", json.dumps(x, ensure_ascii=False))
    ok = [x for x in rg["registered"] if x.get("agent_id")]
    assert len(ok) == 2
    st, ag = call("GET", f"/api/builder/agents/{ok[0]['agent_id']}")
    md = ag["agent"]["draft_spec"]["metadata"]
    log("draft spec", md.get("authoring_mode"), md.get("template"), md.get("tags"),
        [t.get("id") for t in ag["agent"]["draft_spec"]["spec"].get("tools") or []], ag["validation"].get("ok"))
    assert md["authoring_mode"] == "code" and "migrated-code" in md["tags"]
    st, again = call("POST", f"/api/coding/migrate/tasks/{tid}/register", {})
    assert st == 409  # 한 번씩만
