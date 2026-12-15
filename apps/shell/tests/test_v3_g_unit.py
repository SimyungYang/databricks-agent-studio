"""T190G 데이터 · 지식 — pure helpers of backend.modules.knowledge_hub (+ memory setting)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.errors import Problem
from backend.modules import knowledge_hub as kh

P1 = {"id": "p1", "key": "zz-test", "name": "시험 과제"}
P2 = {"id": "p2", "key": "hr-regs", "name": "인사 규정"}


def test_status_vocabulary():
    assert kh.status_of("genie", "ready", open_=True) == "ready"
    assert kh.status_of("genie", "building", open_=True) == "preparing"
    assert kh.status_of("genie", "ready", open_=False) == "locked"
    assert kh.status_of("search", "indexing", open_=True, index={"ready": False, "state": "PROVISIONING"}) == "preparing"
    assert kh.status_of("search", "indexing", open_=True, index={"ready": True}) == "ready"
    assert kh.status_of("search", "ready", open_=True, index={"ready": False, "state": "FAILED_SYNC"}) == "failed"
    assert kh.status_of("terms", "failed", open_=True) == "failed"
    assert kh.status_of("search", "building", open_=True, index=None, last_error="AI_FUNCTION…") == "failed"
    assert kh.status_of("genie", "building", open_=True, last_error="x") == "failed"


def test_space_project_prefix():
    keys = ["zz-test", "zz", "hr-regs"]
    assert kh.space_project("zz-test · 숙박 예약 데이터", keys) == "zz-test"
    assert kh.space_project("hr-regs · 휴가", keys) == "hr-regs"
    assert kh.space_project("글로벌 마케팅 캠페인 성과 (Genie)", keys) is None
    assert kh.space_project(None, keys) is None


YAML_A = """version: 1.1
source: samples.wanderbricks.bookings
dimensions:
  - name: check_in_month
    expr: "DATE_TRUNC('MONTH', check_in)"
measures:
  - name: revenue
    expr: SUM(total_amount)
  - name: bookings
    expr: COUNT(1)
"""
YAML_B = """version: 1.1
source: samples.wanderbricks.bookings
measures:
  - name: Revenue
    expr: SUM(total_amount) FILTER (WHERE status = 'confirmed')
"""


def test_metric_yaml_and_conflicts():
    a = kh.parse_metric_yaml(YAML_A)
    assert a["source"] == "samples.wanderbricks.bookings" and a["dimensions"] == ["check_in_month"]
    assert a["measures"] == {"revenue": "SUM(total_amount)", "bookings": "COUNT(1)"}
    assert kh.parse_metric_yaml("::: not yaml")["measures"] == {}
    b = kh.parse_metric_yaml(YAML_B)
    views = [{"fq": "c.s.mv_a", "measures": a["measures"]}, {"fq": "c.s.mv_b", "measures": b["measures"]},
             {"fq": "c.s.mv_c", "measures": {"bookings": "count(1)"}}]
    cf = kh.metric_conflicts(views)
    assert [c["name"] for c in cf] == ["revenue"]  # bookings: same expression (case · space) → not a conflict
    assert {s["mv"] for s in cf[0]["sides"]} == {"c.s.mv_a", "c.s.mv_b"} and cf[0]["resolved"] is None
    views[1]["cert"] = "certified"
    assert kh.metric_conflicts(views)[0]["resolved"] == "c.s.mv_b"


def test_comment_and_cert_sql():
    assert kh.comment_sql("c.s.t", None, "예약 표") == "COMMENT ON TABLE `c`.`s`.`t` IS '예약 표'"
    assert kh.comment_sql("c.s.t", "check_in", "체크인 날짜 'KST'") == \
        "ALTER TABLE `c`.`s`.`t` ALTER COLUMN `check_in` COMMENT '체크인 날짜 \\'KST\\''"
    with pytest.raises(Problem):
        kh.comment_sql("c.s.t", "bad col;", "x")
    with pytest.raises(Problem):
        kh.comment_sql("c.s.t; DROP", None, "x")
    assert kh.cert_sql("c.s.mv", "certified") == "SET TAG ON TABLE `c`.`s`.`mv` `system.certification_status` = `certified`"
    with pytest.raises(Problem):
        kh.cert_sql("c.s.mv", "gold")


def test_sensitive_and_drafts():
    assert kh.sensitive_hits("phone_no", "연락처") and kh.sensitive_hits("memo", "a@b.com 로 보냄")
    assert kh.sensitive_hits("check_in", "체크인 날짜") == []
    out = kh.parse_drafts('설명: {"table": "숙박 예약", "columns": [{"name": "a", "comment": "가"}, '
                          '{"name": "zz", "comment": "없는 열"}, {"name": "b", "comment": " "}]}', {"a", "b"}, True)
    assert out == {"table": "숙박 예약", "columns": [{"name": "a", "comment": "가"}]}
    assert kh.parse_drafts("no json", {"a"}, True) == {"table": None, "columns": []}
    assert kh.parse_drafts('{"table": "x", "columns": []}', set(), False)["table"] is None
    p = kh.draft_prompt({"name": "c.s.t", "comment": None}, [{"name": "a", "type": "int"}], [[1, 2]])
    assert "c.s.t" in p and "- a (int)" in p and "1 | 2" in p


def _conn(cid, kind, ref, status="ready", project="p1", **cfg):
    return {"id": cid, "project_id": project, "kind": kind, "name": f"n_{cid}", "display_name": f"블록 {cid}",
            "description": "", "status": status, "resource_ref": ref, "config": cfg, "retrieval": None,
            "updated_at": None}


def test_merge_ready_registered_discovered_locked():
    conns = [_conn("c1", "genie", "sp1", genie={"tables": ["c.s.a", "c.s.b"], "examples": [1]}),
             _conn("c2", "search", "cat.agt_zz_test.kb_x_idx", status="indexing", ingest={"source": "/Volumes/c/s/v/f"}),
             _conn("c3", "genie", "sp9", project="p2"),
             _conn("c4", "terms", None, items=[{"term": "a"}])]
    spaces = {"sp1": {"title": "zz-test · 숙박"}, "sp2": {"title": "zz-test · 새 공간"}, "sp3": {"title": "다른 것"}}
    assets = {"zz-test": {"metric_views": [{"fq": "cat.agt_zz_test.mv_a", "comment": "예약 지표",
                                            "measures": {"r": "SUM(x)"}, "dimensions": ["d"], "cert": "certified"}],
                          "indexes": ["cat.agt_zz_test.kb_x_idx", "cat.agt_zz_test.kb_y_idx"]}}
    idx = {"cat.agt_zz_test.kb_x_idx": {"ready": True, "indexed_rows": 24}, "cat.agt_zz_test.kb_y_idx": {"ready": False}}
    items = kh.merge_ready(projects=[P1, P2], member_keys={"zz-test"}, conns=conns, usage={"c1": 2, "sp2": 1},
                           spaces=spaces, assets=assets, index_status=idx, links={"host": "https://h"})
    by = {i["id"]: i for i in items}
    assert by["c1"]["status"] == "ready" and by["c1"]["used_by"] == 2 and by["c1"]["source"] == "표 2개 · c.s"
    assert by["c1"]["link"] == "https://h/genie/rooms/sp1"
    assert by["c2"]["status"] == "ready" and by["c2"]["detail"] == "조각 24개"  # index became ready
    assert by["c3"]["status"] == "locked" and by["c3"]["member"] is False  # other project · cannot open the space
    assert by["c4"]["kind_label"] == "업무 용어" and by["c4"]["detail"] == "용어 1개"
    assert by["genie:sp2"]["name"] == "새 공간" and by["genie:sp2"]["registered"] is False and by["genie:sp2"]["used_by"] == 1
    assert "genie:sp3" not in by  # not titled with a project key
    assert by["metric_view:cat.agt_zz_test.mv_a"]["detail"] == "측정값 1개 · 나눠 보기 1개"
    assert by["search:cat.agt_zz_test.kb_y_idx"]["status"] == "preparing"
    assert "search:cat.agt_zz_test.kb_x_idx" not in by  # registered → not listed twice
    assert items[-1]["status"] == "locked"  # locked last
    assert [i["id"] for i in kh.filter_items(items, kind="metric_view")] == ["metric_view:cat.agt_zz_test.mv_a"]
    assert {i["id"] for i in kh.filter_items(items, q="kb_y")} == {"search:cat.agt_zz_test.kb_y_idx"}


def test_merge_ready_spaces_unknown_keeps_member_open():
    conns = [_conn("c1", "genie", "sp1")]
    items = kh.merge_ready(projects=[P1], member_keys={"zz-test"}, conns=conns, usage={}, spaces=None,
                           assets={}, index_status={}, links={})
    assert items[0]["status"] == "ready"
    items = kh.merge_ready(projects=[P1], member_keys={"zz-test"}, conns=conns, usage={}, spaces={},
                           assets={}, index_status={}, links={})
    assert items[0]["status"] == "locked"  # list readable and the space is not in it


def test_attach_fragment_and_usage():
    g = kh.attach_fragment({"kind": "genie", "ref": "sp1", "name": "숙박", "name_key": "stay data"})
    assert g["tools"][0] == {"kind": "genie_agent", "id": "genie_stay_data", "space_id": "sp1", "auth": "user",
                             "risk": "read", "description": "숙박 — 표 데이터 질문(건수 · 합계 · 추이)에 답한다"}
    s = kh.attach_fragment({"kind": "search", "ref": "c.s.kb_idx", "name": "규정", "retrieval": {"mode": "ann"}})
    assert s["knowledge"][0]["block"] == "c.s.kb_idx" and s["knowledge"][0]["retrieval"] == {"mode": "ann"}
    assert kh.attach_fragment({"kind": "metric_view", "ref": "c.s.mv", "name": "m"})["genie_sources"] == ["c.s.mv"]
    agents = [{"draft_spec": {"spec": {"knowledge": [{"block": "c.s.kb_idx"}],
                                       "tools": [{"kind": "genie_agent", "space_id": "sp1"}]}}},
              {"draft_spec": {"spec": {"tools": [{"kind": "genie_agent", "space_id": "sp1"}]}}}, {"draft_spec": None}]
    assert kh.usage_by_ref(agents) == {"c.s.kb_idx": 1, "sp1": 2}


def test_memory_setting_only_touches_memory():
    from backend.modules import memory

    draft = {"metadata": {"name": "a"}, "spec": {"model": {"service": "m"}, "memory": {"session": True}}}
    out = memory.apply_memory_setting(draft, memory.AgentMemoryIn(long_term="per_user", retention_days=30))
    assert out["spec"]["memory"] == {"session": True, "long_term": "per_user", "retention_days": 30}
    assert out["spec"]["model"] == {"service": "m"} and draft["spec"]["memory"] == {"session": True}
    assert memory.apply_memory_setting(None, SimpleNamespace(long_term="off", session=False, retention_days=None)) \
        == {"spec": {"memory": {"long_term": "off", "session": False}}}


def test_ingest_without_meta_fields_uses_typed_empty_map():
    """실측 2026-12-15: 메타 필드 없이 만들면 map() 이 NullType 이라 ai_prep_search 가 거부 → 형을 붙인 빈 map."""
    from test_data_memory_unit import BASE, ingest

    s = ingest.chunk_sql(ingest.Config.from_dict(BASE | {"meta_fields": []}))
    assert "ai_prep_search(parsed, CAST(map() AS MAP<STRING, STRING>))" in s and "map())" not in s
