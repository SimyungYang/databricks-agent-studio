"""T190G2 데이터 · 지식 — 줄 메뉴 권한 · 보관 보기 · 진행 · 실패 원인 · 삭제 계획 · 갱신 이력 · 붙일 에이전트 · 문제함 빈틈."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.errors import Problem
from backend.modules import data_connect as dc
from backend.modules import knowledge_hub as kh

NOW = datetime(2026, 12, 16, 1, 0, tzinfo=timezone.utc)
P1 = {"id": "p1", "key": "zz-v3b", "name": "시험 과제", "status": "active", "owner_email": "o@x.com"}


def _x(email="me@x.com", groups=(), admin=False):
    return SimpleNamespace(email=email, groups=frozenset(groups), is_admin=admin)


def _conn(cid, kind="search", status="ready", ref="c.s.kb_a_idx", by="me@x.com", **cfg):
    return {"id": cid, "project_id": "p1", "kind": kind, "name": f"n_{cid}", "display_name": f"블록 {cid}",
            "description": "", "status": status, "resource_ref": ref, "config": cfg, "retrieval": None,
            "updated_at": None, "created_by": by}


def test_failure_reason_plain_words():
    r = dc.failure_reason("PERMISSION_DENIED: User does not have READ VOLUME", [
        {"step": "files", "status": "succeeded"}, {"step": "parse", "status": "failed"}])
    assert r["title"] == "권한이 없어 멈췄습니다" and r["step"] == "parse" and r["step_label"] == "읽기"
    assert dc.failure_reason('ai_prep_search ... "NullType" data type')["title"] == "문서 조각을 나누지 못했습니다"
    assert dc.failure_reason("TimeoutError: SQL timed out")["title"] == "시간 안에 끝나지 않았습니다"
    assert dc.failure_reason("boom")["title"] == "작업이 끝나지 못했습니다"
    assert dc.failure_reason(None) is None


def test_progress_running_failed_indexing():
    run = {"kind": "rag_ingest", "status": "running", "started_at": NOW - timedelta(minutes=5), "steps": []}
    p = dc.progress_of(_conn("c1", status="building"), [run], NOW, run_url="https://h/jobs/1/runs/2")
    assert p["phase"] == "running" and p["pct"] == 20 and p["eta"] == "약 20분 남음" and p["expected_s"] == 1500
    assert [s["label"] for s in p["steps"]][:2] == ["파일 확인", "읽기"] and p["run_url"].endswith("/runs/2")
    late = dc.progress_of(_conn("c1", status="building"), [run | {"started_at": NOW - timedelta(minutes=40)}], NOW)
    assert late["pct"] == 95 and "예상보다" in late["eta"]
    # 첫 색인이 실패한 블록을 다시 시도(rag_refresh) — 조각이 없으면 첫 색인 시간(약 25분)으로 안내
    rr = dc.progress_of(_conn("c1", status="building"), [run | {"kind": "rag_refresh"}], NOW)
    assert rr["expected_s"] == 1500
    rr2 = dc.progress_of(_conn("c1", status="ready", chunks=10), [run | {"kind": "rag_refresh"}], NOW)
    assert rr2["expected_s"] == 600
    failed = dc.progress_of(_conn("c1", status="building", last_error="x"), [
        {"kind": "rag_ingest", "status": "failed", "started_at": NOW, "result": {"error": "403 Forbidden"},
         "steps": [{"step": "files", "status": "failed"}]}], NOW)
    assert failed["phase"] == "failed" and failed["can_retry"] and failed["error"]["step_label"] == "파일 확인"
    old = dc.progress_of(_conn("c1"), [{"kind": "rag_ingest", "status": "failed", "result": {"error": "x"}, "steps": []}], NOW)
    assert old["steps"] == []  # 단계 기록 없는 옛 실패는 원인만
    idx = dc.progress_of(_conn("c1", status="indexing", index_status={"state": "PROVISIONING", "indexed_rows": 3}),
                         [{"kind": "rag_ingest", "status": "succeeded", "steps": []}], NOW)
    assert idx["phase"] == "indexing" and idx["index"]["rows"] == 3
    assert dc.progress_of(_conn("c1"), [], NOW)["phase"] == "done"


def test_deleted_marker():
    assert dc.is_deleted(_conn("c", status="archived", deleted={"results": []}))
    assert not dc.is_deleted(_conn("c", status="archived"))


def test_can_delete_creator_owner_admin_only():
    c = _conn("c1", by="maker@x.com")
    assert dc.can_delete(_x("maker@x.com", ["agt-zz-v3b-developers"]), P1, c)
    assert not dc.can_delete(_x("dev@x.com", ["agt-zz-v3b-developers"]), P1, c)
    assert dc.can_delete(_x("own@x.com", ["agt-zz-v3b-owners"]), P1, c)
    assert dc.can_delete(_x("adm@x.com", admin=True), P1, c)


def test_delete_plan_by_kind():
    g = dc.delete_plan(_conn("g", kind="genie", ref="sp1"))
    assert [o["what"] for o in g] == ["genie_space"]
    s = dc.delete_plan(_conn("s", ingest={"catalog": "c", "schema": "s", "block": "a"}, schedule={"job_id": 9}))
    assert [o["what"] for o in s] == ["index", "table", "table", "table", "job"]
    assert {o["name"] for o in s if o["what"] == "table"} == {"c.s.kb_a_chunks", "c.s.kb_a_parsed", "c.s.kb_a_evalset"}
    assert dc.delete_plan(_conn("t", kind="terms", ref=None)) == []  # 앱 목록에서만
    with pytest.raises(Problem):
        dc.delete_plan(_conn("m", kind="metric_view", ref="c.s.x; DROP"))


def test_delete_one_falls_back_to_app_identity(monkeypatch):
    calls = []

    class W:
        def __init__(self, who):
            self.who = who
            self.genie = SimpleNamespace(trash_space=self.trash)

        def trash(self, sid):
            calls.append((self.who, sid))
            if self.who == "user":
                raise RuntimeError("PERMISSION_DENIED: not the owner")

    monkeypatch.setattr(dc.DBX, "user", lambda t: W("user"))
    monkeypatch.setattr(dc.DBX, "sp", lambda: W("app"))
    r = dc._delete_one("tok", {"what": "genie_space", "label": "g", "name": "sp1"})
    assert r["ok"] and r["by"] == "app" and calls == [("user", "sp1"), ("app", "sp1")]

    class Gone(W):
        def trash(self, sid):
            raise RuntimeError("RESOURCE_DOES_NOT_EXIST: space")
    monkeypatch.setattr(dc.DBX, "user", lambda t: Gone("user"))
    r = dc._delete_one("tok", {"what": "genie_space", "label": "g", "name": "sp1"})
    assert r["ok"] and r["already_gone"]


def test_history_rows_labels():
    ev = [{"action": "data.rag_ingest.failed", "actor": "system:data", "at": "t2", "detail": {}},
          {"action": "data.retrieval.choose", "actor": "a@x.com", "at": "t1", "detail": {"label": "하이브리드"}},
          {"action": "data.search.create", "actor": "a@x.com", "at": "t0", "detail": {}},
          {"action": "data.unknown.thing", "actor": "a@x.com", "at": "t0", "detail": {}}]
    rows = dc.history_rows(ev)
    assert [r["what"] for r in rows] == ["첫 색인 실패", "검색 설정 바꿈", "처음 만듦"]
    assert rows[0]["by"] == "작업 결과" and rows[1]["memo"] == "하이브리드"


def test_eval_summary_accuracy():
    s = dc.eval_summary({"eval_run_id": "r", "eval_run_status": "DONE", "num_questions": 5, "num_done": 5, "num_correct": 4})
    assert s["pct"] == 80 and not s["running"]
    assert dc.eval_summary({"eval_run_status": "RUNNING", "num_questions": 5, "num_done": 1})["running"]
    assert dc.eval_summary({})["pct"] is None
    # 실측: 끝난 실행은 num_done 을 빼고 옴
    assert dc.eval_summary({"eval_run_status": "DONE", "num_questions": 3, "num_correct": 3})["pct"] == 100


def test_merge_ready_archived_and_row_perms():
    conns = [_conn("c1", by="maker@x.com"), _conn("c2", status="archived", archived_from="ready", ref="c.s.kb_b_idx"),
             _conn("c3", status="archived", ref="c.s.kb_c_idx", deleted={"by": "me@x.com", "results": []})]
    idx = {"c.s.kb_a_idx": {"ready": True}, "c.s.kb_b_idx": {"ready": True}}
    items = kh.merge_ready(projects=[P1], member_keys={"zz-v3b"}, conns=conns, usage={}, spaces={}, assets={},
                           index_status=idx, links={}, roles={"zz-v3b": {"developers", "users"}}, me="dev@x.com",
                           progress={"c1": {"phase": "done"}})
    by = {i["id"]: i for i in items}
    assert "c3" not in by  # 지운 것은 보이지 않음
    assert by["c2"]["archived"] and by["c2"]["status"] == "ready"  # 보관 전 상태로 판정
    assert by["c1"]["can_edit"] and by["c1"]["can_archive"] and by["c1"]["can_refresh"]
    assert not by["c1"]["can_delete"]  # 만든 사람 · 과제 오너 · 관리자만
    assert by["c1"]["progress"] == {"phase": "done"}
    mine = kh.merge_ready(projects=[P1], member_keys={"zz-v3b"}, conns=conns[:1], usage={}, spaces={}, assets={},
                          index_status=idx, links={}, roles={"zz-v3b": {"developers"}}, me="maker@x.com")
    assert mine[0]["can_delete"]
    ro = kh.merge_ready(projects=[P1], member_keys={"zz-v3b"}, conns=conns[:1], usage={}, spaces={}, assets={},
                        index_status=idx, links={}, roles={"zz-v3b": {"users"}}, me="u@x.com")
    assert not ro[0]["can_edit"] and ro[0]["lock"]


def test_attach_rows_only_editable_drafts(monkeypatch):
    projects = {"zz-v3b": P1, "zz-test": P1 | {"id": "p2", "key": "zz-test"}, "old": P1 | {"id": "p3", "key": "old", "status": "archived"}}

    def ag(i, key, created_by="me@x.com", hub="private", mode="nocode", refs=()):
        return {"id": i, "name": f"a{i}", "display_name": f"에이전트 {i}", "project_key": key, "hub_status": hub,
                "created_by": created_by, "draft_updated_at": None,
                "draft_spec": {"metadata": {"authoring_mode": mode}, "spec": {"knowledge": [{"block": r} for r in refs]}}}
    agents = [ag("1", "zz-test"), ag("2", "zz-v3b", refs=["c.s.kb_a_idx"]), ag("3", "zz-v3b", mode="code"),
              ag("4", "zz-v3b", created_by="other@x.com"), ag("5", "zz-v3b", hub="retired"), ag("6", "old")]
    x = _x("me@x.com", ["agt-zz-v3b-developers", "agt-zz-test-developers"])
    rows = kh.attach_rows(agents, projects, "c.s.kb_a_idx", "zz-v3b", x)
    ids = [r["id"] for r in rows]
    assert "4" not in ids and "5" not in ids and "6" not in ids  # 남의 '나만' 초안 · 보관 · 과제 보관
    assert ids[0] == "3" and ids[-1] == "1"  # 같은 과제 먼저 (붙어 있는 것은 뒤), 다른 과제 끝
    by = {r["id"]: r for r in rows}
    assert by["2"]["attached"] and not by["2"]["can_attach"]
    assert not by["3"]["can_attach"] and "코드" in by["3"]["why"]
    owner = kh.attach_rows(agents, projects, "x", "zz-v3b", _x("own@x.com", ["agt-zz-v3b-owners"]))
    assert "4" in [r["id"] for r in owner]  # 과제 오너는 '나만' 초안도


def test_gaps_native_filter_and_merge():
    assert kh.is_gap_native({"category": "retrieval", "title": "x"})
    assert kh.is_gap_native({"title": "답에 근거 문서가 없음"})
    assert not kh.is_gap_native({"category": "latency", "title": "느린 응답"})
    a = {"id": "ag1", "display_name": "규정 비서"}
    rows = [kh.gap_view("app", {"id": f"i{n}", "cause_label": "retrieval_miss", "trace_id": f"t{n}", "status": "open",
                                "last_seen": f"2026-12-1{n}"}, a, P1) for n in (1, 2)]
    nat = [kh.gap_view("native", {"id": "iss9", "title": "missing context", "trace_ids": ["t9"], "trace_count": 3,
                                  "status": "PENDING", "last_seen": "2026-12-15", "url": "https://h/ml"}, a, P1)]
    out = kh.merge_gaps([rows, nat])
    assert len(out) == 2
    app = next(g for g in out if g["source"] == "app")
    assert app["count"] == 2 and app["id"] == "app:i1,i2" and app["title"] == "문서 · 용어 빈틈"
    n = next(g for g in out if g["source"] == "native")
    assert n["id"] == "native:ag1:iss9" and n["href"] == "https://h/ml" and n["count"] == 3


def test_ingest_failure_result_carries_steps(monkeypatch, capsys):
    """실패한 결과 줄에도 단계 기록 — 화면이 '어느 단계에서 멈췄는지' 보임."""
    from test_data_memory_unit import BASE, ingest

    class Boom(Exception):
        pass

    def fake_run(w, cfg):
        steps = [{"step": "files", "status": "succeeded"}, {"step": "parse", "status": "failed"}]
        e = Boom("PERMISSION_DENIED")
        e.steps = steps
        raise e
    monkeypatch.setattr(ingest, "run", fake_run)
    monkeypatch.setattr("databricks.sdk.WorkspaceClient", lambda *a, **k: None)
    out = []
    import platform_core.jobs as pj
    monkeypatch.setattr(pj, "emit_result", lambda r: out.append(r))
    with pytest.raises(Boom):
        ingest.main(["--config_b64", dc.encode_payload(BASE)])
    assert out[0]["ok"] is False and [s["step"] for s in out[0]["steps"]] == ["files", "parse"]


def test_progress_reads_iso_strings_from_rows():
    run = {"kind": "genie_build", "status": "queued", "started_at": (NOW - timedelta(minutes=1)).isoformat(), "steps": []}
    p = dc.progress_of(_conn("g", kind="genie", status="building"), [run], NOW.isoformat())
    assert p["elapsed_s"] == 60 and p["queued"] and p["pct"] == 20 and p["eta"] == "약 4분 남음"
