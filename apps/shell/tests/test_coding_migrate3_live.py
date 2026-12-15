"""T190K3 — 기존 코드 옮기기 3 실측 (로컬 셸 + 실제 워크스페이스, 시험 과제 zz-test).

    DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python apps/shell/tests/e2e/local_server.py --port 8763 --ui none
    AS_IT_K3=1 AS_K3_API=http://127.0.0.1:8763 .venv311/bin/python -m pytest apps/shell/tests/test_coding_migrate3_live.py -s -p no:cacheprovider

흐름: 찾기(원래 기능표 · 세션 · 기억 · 환경 변수) → 계획(과제 모델 서비스 · 저장소 · 시크릿 범위 · 평가 변환 미리보기)
→ 옮기기(옮기기 모델 ≠ 에이전트 모델 · 세션 · 기억 · 비밀 값 · 고른 평가 행 · 채점 방법) → 바꿀 코드 차이 → 확인 전 저장 막힘
→ 확인 → 저장 → 시험 실행(서버리스) → 초안 등록(Spec memory).
만드는 것: 워크스페이스 폴더 /Users/<나>/zz-t190k3-migrated/<에이전트>(-n) · 실험 <폴더>-traces · dev-slice 초안 에이전트.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

import pytest
import yaml

pytestmark = pytest.mark.skipif(os.environ.get("AS_IT_K3") != "1", reason="live — AS_IT_K3=1 + 로컬 셸")
API = os.environ.get("AS_K3_API", "http://127.0.0.1:8763")
SRC = os.environ.get("AS_K3_SRC", "/Workspace/Users/me@example.com/zz-t190k-migrate-src")
OUT = "/Workspace/Users/me@example.com/zz-t190k3-migrated"
RUN_TEST = os.environ.get("AS_K3_RUN", "1") == "1"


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
    print("[k3]", *a, flush=True)


def test_migrate3_end_to_end():
    t0 = time.time()
    st, sc = call("POST", "/api/coding/migrate/scan", {"project_key": "zz-test", "source": "workspace", "path": SRC})
    assert st == 200, sc
    by = {a["name"]: a for a in sc["agents"]}
    cs, faq = by["cs_router"], by["faq_bot"]
    log(f"찾기 {time.time() - t0:.1f}초 · 파일 {sc['files']}")
    fcs = {f["id"]: f for f in cs["features"]}
    log("cs_router 기능표:", [(f["label"], f["state_label"], f["count"]) for f in cs["features"]])
    log("faq_bot 기능표:", [(f["label"], f["state_label"], f["count"]) for f in faq["features"]])
    for k in ("model", "session", "memory", "function", "web_search", "eval", "secrets"):
        assert k in fcs, k
    assert cs["runtime_found"]["session"]["name"] == "InMemorySessionService"
    assert {s["name"]: s["suggest"] for s in cs["runtime_found"]["secrets"]} == {"CRM_API_KEY": "secret", "GOOGLE_API_KEY": "drop"}
    assert faq["runtime_found"]["session"]["name"] == "MemorySaver"

    t1 = time.time()
    st, pl = call("GET", f"/api/coding/migrate/scans/{sc['scan_id']}/plan")
    assert st == 200, pl
    log(f"계획 {time.time() - t1:.1f}초 · 모델 {[m['short'] for m in pl['models']]} · 기본 {pl['model']} · 저장소 세션 "
        f"{len(pl['stores']['session'])} · 기억 {len(pl['stores']['memory'])} · 시크릿 범위 {len(pl['scopes'])}")
    assert pl["model"].endswith(".llm") and len(pl["models"]) >= 2 and pl["new_version_draft"] is False
    pcs = next(a for a in pl["agents"] if a["id"] == cs["id"])
    pfaq = next(a for a in pl["agents"] if a["id"] == faq["id"])
    log("cs_router 기본:", pcs["runtime"])
    log("faq_bot 기본:", pfaq["runtime"])
    pv = pcs["eval_preview"][0]
    assert pv["rows_total"] == 3 and pv["rows"][0]["rid"].endswith("#0")
    rids = [r["rid"] for r in pv["rows"][:2]]

    other = next(m["name"] for m in pl["models"] if not m["name"].endswith(".llm") and "claude" in m["name"])
    sess = pl["stores"]["session"][0] if pl["stores"]["session"] else None
    mem = pl["stores"]["memory"][0] if pl["stores"]["memory"] else None
    rt = {cs["id"]: {"session": {"mode": "memory"}, "memory": {"mode": "managed", "store": mem} if mem else {"mode": "off"},
                     "secrets": [{"name": "CRM_API_KEY", "action": "secret", "scope": "zz-t190k3", "key": "crm_api_key"},
                                 {"name": "GOOGLE_API_KEY", "action": "drop"}]},
          faq["id"]: {"session": {"mode": "managed", "store": sess} if sess else {"mode": "memory"}, "secrets": []}}
    slot = next(s for s in pcs["slots"] if s["slot"] == "google_search")
    tools = {cs["id"]: [{"slot": "google_search", **slot["choice"],
                         "spec": next((o["spec"] for o in slot["options"] if o["key"] == slot["choice"].get("key")), None)}]}
    t2 = time.time()
    st, cv = call("POST", "/api/coding/migrate/convert", {
        "scan_id": sc["scan_id"], "agent_ids": [cs["id"], faq["id"]], "tools": tools,
        "eval_rows": {cs["id"]: rids}, "scorer": {"match": "contains", "args": True},
        "model": other, "agent_model": pl["model"], "runtime": rt})
    assert st == 202, cv
    assert cv["model"] == other and cv["agent_model"] == pl["model"]
    task = cv["task_id"]
    for _ in range(120):
        st, tv = call("GET", f"/api/coding/migrate/tasks/{task}")
        if tv["state"] == "done":
            break
        time.sleep(3)
    log(f"옮기기 {time.time() - t2:.1f}초 · {[(i['name'], i['state'], i.get('seconds'), i.get('error')) for i in tv['items']]}")
    assert all(i["state"] == "done" for i in tv["items"]), tv["items"]
    ics = next(i for i in tv["items"] if i["id"] == cs["id"])
    ifaq = next(i for i in tv["items"] if i["id"] == faq["id"])
    d = {x["path"]: x for x in ics["diffs"]}
    log("cs_router 차이:", [(x["path"], x["kind"], x["add"], x["del"]) for x in ics["diffs"]])
    assert ics["diffs"][0]["path"] == "agent.py" and d["agent.py"]["was"] == "cs_router/agent.py"
    assert d["requirements.txt"]["was"] == "requirements.txt"
    assert ics["llm_model"] == other and ics["model"] == pl["model"]
    app = yaml.safe_load(ics["files"]["app.yaml"])
    env = {e["name"]: e for e in app["env"]}
    assert env["CRM_API_KEY"]["valueFrom"] == "crm-api-key" and "GOOGLE_API_KEY" not in env
    bundle = yaml.safe_load(ics["files"]["databricks.yml"])
    assert any((r.get("secret") or {}).get("key") == "crm_api_key" for r in bundle["resources"]["apps"]["agent_app"]["resources"])
    assert len(ics["files"]["eval/dataset.jsonl"].splitlines()) == 2  # 고른 2행만
    assert "MATCH = 'contains'" in ics["files"]["eval/scorers.py"]
    assert "GOOGLE_API_KEY" not in ics["files"]["agent.py"] or "drop" in ics["files"]["agent.py"].lower()
    if mem:
        assert "AGENT_MEMORY_STORE" in ics["files"]["app.yaml"] and "databricks-agentbricks" in ics["files"]["requirements.txt"]
        log("cs_router 기억 코드:", [ln.strip() for ln in ics["files"]["agent.py"].splitlines() if "memory" in ln.lower()][:6])
    if sess:
        assert "databricks-agentbricks[langgraph]==0.12.0" in ifaq["files"]["requirements.txt"]
        assert "checkpointer" in ifaq["files"]["agent.py"]
        log("faq_bot 세션 코드:", [ln.strip() for ln in ifaq["files"]["agent.py"].splitlines() if "checkpointer" in ln or "thread_config" in ln][:6])

    st, r = call("POST", "/api/coding/migrate/save", {"task_id": task, "folder": OUT})
    assert st == 409 and r.get("code") == "MIGRATE_NOT_REVIEWED", r
    st, r = call("GET", f"/api/coding/migrate/tasks/{task}/zip")
    assert st == 409
    st, tv = call("POST", f"/api/coding/migrate/tasks/{task}/review", {"agent_ids": [cs["id"], faq["id"]]})
    assert st == 200 and all(i.get("reviewed") for i in tv["items"])
    st, r = call("POST", "/api/coding/migrate/save", {"task_id": task, "folder": OUT})
    assert st == 200, r
    log("저장:", [s["folder"] for s in r["saved"]])

    if RUN_TEST:
        t3 = time.time()
        st, tv = call("POST", f"/api/coding/migrate/tasks/{task}/test", {})
        assert st == 202, tv
        for _ in range(160):
            st, tv = call("GET", f"/api/coding/migrate/tasks/{task}/test")
            if all((i.get("test") or {}).get("state") != "running" for i in tv["items"]):
                break
            time.sleep(8)
        for i in tv["items"]:
            tt = i.get("test") or {}
            log(f"시험 {i['name']}: {tt.get('state')} · {tt.get('message') or ''} · {tt.get('import_error') or ''}")
            for x in tt.get("results") or []:
                log("   ", x.get("question"), "→", (x.get("answer") or x.get("error") or "")[:160], "·", x.get("seconds"), "초 · 트레이스", bool(x.get("trace_url")))
        log(f"시험 실행 {time.time() - t3:.0f}초")

    st, rg = call("POST", f"/api/coding/migrate/tasks/{task}/register", {})
    assert st == 200, rg
    log("등록:", [(x.get("name"), x.get("display_name"), x.get("tools"), (x.get("eval") or {}).get("state"), x.get("error")) for x in rg["registered"]])
    dcs = next(x for x in rg["registered"] if x["id"] == cs["id"])
    st, a = call("GET", f"/api/builder/agents/{dcs['agent_id']}")
    assert st == 200, a
    spec = (a.get("agent") or a).get("draft_spec") or {}
    log("Spec memory:", (spec.get("spec") or {}).get("memory"))
    if mem:
        assert ((spec.get("spec") or {}).get("memory") or {}).get("long_term") == "per_user"
