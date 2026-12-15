"""Unit tests — external source gallery · catalog explorer · semantics · skill hub (pure functions, no network/DB)."""

import time
from pathlib import Path

import pytest

from backend.errors import Problem
from backend.modules import catalog_browse as cb
from backend.modules import connectors as cn
from backend.modules import knowledge_semantics as ks
from backend.modules import skill_hub as sh

REPO = Path(__file__).resolve().parents[3]


# ── connectors: catalog ──────────────────────────────────────────────────────────
def test_gallery_has_37_sources_in_six_groups_with_methods():
    assert len(cn.CONNECTORS) == 37 and len({c["id"] for c in cn.CONNECTORS}) == 37
    counts = {c: sum(1 for i in cn.CONNECTORS if i["category"] == c) for c, _ in cn.CATEGORIES}
    assert counts == {"collab": 6, "business": 9, "message": 4, "database": 8, "files": 4, "other": 6}
    for c in cn.CONNECTORS:
        assert c["methods"] and c["method"] in cn.METHOD_LABEL and c["agent_use"]
        for m in c["methods"]:
            assert m["path"] in cn.PATH_FEATURE and m["auth"] in ("oauth_ui", "password", "token", "none")


def test_gated_follows_release_status():
    assert cn.BY_ID["confluence"]["gated"] is False          # GA
    assert cn.BY_ID["sharepoint"]["gated"] is True           # Beta → 관리자 승인
    assert cn.BY_ID["oracle"]["gated"] is False              # 연합 GA
    assert cn.BY_ID["mcp"]["gated"] is True                  # 확인 필요


def test_search_filters_name_category_method():
    assert [c["id"] for c in cn.search_connectors(cn.CONNECTORS, "sales")] == ["salesforce"]
    db = cn.search_connectors(cn.CONNECTORS, category="database")
    assert len(db) == 8 and all(c["category"] == "database" for c in db)
    live = cn.search_connectors(cn.CONNECTORS, method="live")
    assert {"oracle", "snowflake", "delta_sharing", "sap"} <= {c["id"] for c in live}
    assert cn.search_connectors(cn.CONNECTORS, "문서 검색", category="collab")  # Korean agent-use text


def test_page_of_bounds():
    r = cn.page_of(list(range(45)), 3, 20)
    assert r["items"] == list(range(40, 45)) and r["total"] == 45 and r["page"] == 3
    assert cn.page_of(list(range(5)), 9, 20)["page"] == 1


# ── connectors: builders ─────────────────────────────────────────────────────────
def test_remote_view_sql_quotes_and_validates():
    s = cn.remote_view_sql("c.s.ext_x_t", "conn_a", "POSTGRESQL", "mes", "public.downtime", ["id", "line"])
    assert s.startswith("CREATE OR REPLACE VIEW `c`.`s`.`ext_x_t`")
    assert "remote_query('conn_a', database => 'mes', query => 'SELECT id, line FROM public.downtime')" in s
    with pytest.raises(Problem):
        cn.remote_view_sql("c.s.v", "conn", "POSTGRESQL", None, "public.t; drop table x")
    with pytest.raises(Problem):
        cn.remote_view_sql("c.s.v", "conn", "POSTGRESQL", None, "public.t", ["a b"])


def test_lfc_pipeline_body_query_based():
    b = cn.lfc_pipeline_body("p", "conn", ["rnacen.rnc_database"], "cat", "sch", database="db", cursor="id",
                             prefix="ext_x_")
    assert b["continuous"] is False and b["serverless"] is True
    o = b["ingestion_definition"]["objects"][0]["table"]
    assert o == {"source_schema": "rnacen", "source_table": "rnc_database", "destination_catalog": "cat",
                 "destination_schema": "sch", "destination_table": "ext_x_rnc_database", "source_catalog": "db",
                 "table_configuration": {"query_based_connector_config": {"cursor_columns": ["id"]}}}
    with pytest.raises(Problem):
        cn.lfc_pipeline_body("p", "conn", [], "c", "s")


def test_connection_options_default_port_and_required():
    o = cn.connection_options("POSTGRESQL", cn.NewAccount(host="h", user="u", password="p"))
    assert o == {"host": "h", "port": "5432", "user": "u", "password": "p"}
    assert cn.connection_options("ORACLE", cn.NewAccount(host="h", user="u", password="p", database="ORCL"))["service_name"] == "ORCL"
    with pytest.raises(Problem):
        cn.connection_options("MYSQL", cn.NewAccount(host="h", user="u"))


def test_slug_and_redact():
    assert cn.slug("Plant MES (A)", "x") == "plant_mes_a"
    assert cn.slug("설비 데이터", "fallback_1") == "fallback_1"
    assert cn._redact("bad password s3cret!", ["s3cret!", None]) == "bad password ***"


# ── catalog explorer ─────────────────────────────────────────────────────────────
def test_keywords_trim_particles():
    assert cb.keywords("설비별 불량률과 정지 시간을 월별로 보고 싶다")[:3] == ["설비", "불량률", "정지"]
    assert "line_id" in cb.keywords("line_id 기준 집계")


def test_search_sql_is_literal_safe():
    s = cb.search_sql("o'neil", "samples", 5)
    assert "%o\\'neil%" in s and "t.table_catalog = 'samples'" in s and "LIMIT 5" in s


def test_ident_and_paths():
    assert cb.ident("a.b.c") == "`a`.`b`.`c`"
    with pytest.raises(Problem):
        cb.ident("a.b;drop")
    assert cb._check_path("/Volumes/c/s/v/folder/") == "/Volumes/c/s/v/folder"
    with pytest.raises(Problem):
        cb._check_path("/Volumes/c/s/v/../x")
    with pytest.raises(Problem):
        cb._check_path("/tmp/x")


def test_pii_and_kind():
    cols = [{"name": "worker_phone"}, {"name": "line_id"}, {"name": "x", "tags": {"class": "pii"}}, {"name": "성명"}]
    assert cb.pii_columns(cols) == ["worker_phone", "x", "성명"]
    assert cb.table_kind("METRIC_VIEW") == "metric_view" and cb.table_kind("VIEW") == "view" and cb.table_kind("MANAGED") == "table"


def test_folder_stats_counts():
    now = int(time.time() * 1000)
    old = now - 900 * 86400_000
    files = [{"name": "a.pdf", "size": 10, "modified": now}, {"name": "A.pdf", "size": 10, "modified": now},
             {"name": "b.hwp", "size": 5, "modified": old}, {"name": "c.docx", "size": 7, "modified": now}]
    s = cb.folder_stats(files, now)
    assert s["files"] == 4 and s["bytes"] == 32 and s["duplicates"] == 1 and s["old"] == 1 and s["unreadable"] == 1
    assert s["kinds"] == {"PDF": 2, "한글(HWP)": 1, "워드": 1}


# ── semantics ────────────────────────────────────────────────────────────────────
def test_coverage_score():
    assert ks.coverage_score({"comment": "x", "columns": 10, "described": 10, "tags": 1, "wiki": True}) == 100
    assert ks.coverage_score({"comment": None, "columns": 4, "described": 2, "tags": 0, "wiki": False}) == 25


def test_parse_terms_and_page_body():
    out = ks.parse_terms('설명\n[{"term": "OEE", "definition": "설비종합효율", "synonyms": ["종합효율"], '
                         '"tables": ["c.s.t", "bad"], "confidence": 0.9}, {"term": ""}]')
    assert out == [{"term": "OEE", "definition": "설비종합효율", "synonyms": ["종합효율"], "tables": ["c.s.t"],
                    "columns": [], "confidence": 0.9}]
    assert ks.parse_terms("no json") == []
    b = ks.page_body(ks.TermIn(term="OEE", definition="설비종합효율", synonyms=["종합효율"], tables=["c.s.t"]))
    assert "**같은 말** — 종합효율" in b and "`c.s.t`" in b


# ── skill hub ────────────────────────────────────────────────────────────────────
def test_std_meta_reads_category_from_metadata():
    m = sh.std_meta(REPO / "skills_std")
    assert m and all("category" in v and "body" in v for v in m.values())
    assert any(v["category"] for v in m.values())


ITEMS = [
    {"name": "web-search", "ref": "c.p.web-search", "scope": "standard", "status": "certified", "certified": True,
     "risk": "read", "description": "웹 검색", "requires_tools": []},
    {"name": "fault-report", "ref": "c.agt_a.fault-report", "scope": "project", "project_key": "a", "status": "draft",
     "certified": False, "risk": "write", "description": "설비 고장 보고서", "requires_tools": ["genie"],
     "test_summary": {"trigger_accuracy": 0.9}},
    {"name": "qc-sort", "ref": "c.agt_b.qc-sort", "scope": "project", "project_key": "b", "status": "published",
     "latest_status": "in_review", "certified": True, "risk": "read", "description": "불량 분류", "requires_tools": []},
]


def _enriched():
    meta = {"web-search": {"category": "검색 · 조사", "requires_tools": ["web_search"]}}
    return sh.enrich(ITEMS, meta, {"c.agt_a.fault-report": 3, "c.p.web-search": 5}, {"a": "설비 보전", "b": "품질"})


def test_enrich_category_tools_quality():
    e = {i["name"]: i for i in _enriched()}
    assert e["web-search"]["category"] == "검색 · 조사" and e["web-search"]["requires_tools"] == ["web_search"]
    assert e["fault-report"]["category"] == "설비 보전" and e["fault-report"]["quality"] == 90
    assert e["fault-report"]["used_by"] == 3 and e["qc-sort"]["kind"] == "project"


def test_filter_tabs_and_query():
    e = _enriched()
    assert [i["name"] for i in sh.filter_skills(e, tab="project", mine={"a"})] == ["fault-report"]
    assert [i["name"] for i in sh.filter_skills(e, tab="review")] == ["qc-sort"]
    assert [i["name"] for i in sh.filter_skills(e, q="genie")] == ["fault-report"]  # tool name search
    assert [i["name"] for i in sh.filter_skills(e, status="certified")] == ["web-search", "qc-sort"]
    assert sh.tab_counts(e, {"a"}) == {"all": 3, "project": 1, "standard": 1, "review": 1, "draft": 1}


def test_sort_standard_first_then_mine():
    e = _enriched()
    assert [i["name"] for i in sh.sort_skills(e, "standard_first", {"b"})] == ["web-search", "qc-sort", "fault-report"]
    assert [i["name"] for i in sh.sort_skills(e, "popular")][0] == "web-search"


def test_resolve_bundle_skips_unknown():
    e = _enriched()
    b = sh.resolve_bundle({"id": "x", "name": "n", "skills": ["web-search", "nope"]}, {i["name"]: i for i in e},
                          {i["ref"]: i for i in e})
    assert [s["name"] for s in b["skills"]] == ["web-search"] and b["missing"] == 1 and b["shipped"] is True


def test_fixed_skill_routes_win_over_skill_id():
    """skill_hub is mounted before skills (alphabetical) so /api/skills/browse is not read as a skill id."""
    from backend.app import discover_routers

    paths = [r.path for router in discover_routers() for r in router.routes]
    assert paths.index("/api/skills/browse") < paths.index("/api/skills/{skill_id}")
    assert paths.index("/api/skills/bundles") < paths.index("/api/skills/{skill_id}")
    assert "/api/connectors/{connector_id}/setup" in paths and "/api/catalog/search" in paths


# ── 권한 요청 (UC Request for Access) ─────────────────────────────────────────────
def test_rfa_body_and_permission_by_kind():
    b = cb.rfa_body("42", "GROUP_PRINCIPAL", cb.securable_type("volume"), "c.s.v", [cb.read_permission("volume")], "why")
    r = b["requests"][0]
    assert r["behalf_of"] == {"id": "42", "principal_type": "GROUP_PRINCIPAL"}
    assert r["securable_permissions"] == [{"securable": {"type": "VOLUME", "full_name": "c.s.v"}, "permissions": ["READ_VOLUME"]}]
    assert cb.securable_type("view") == "TABLE" and cb.read_permission("table") == "SELECT"


def test_destination_text_and_find_sql():
    assert cb.destination_text({"destination_id": "o@x", "destination_type": "EMAIL",
                                "special_destination": "SPECIAL_DESTINATION_TABLE_OWNER"}) == "소유자 (o@x)"
    assert cb.destination_text({"destination_id": "#data", "destination_type": "SLACK"}) == "Slack #data"
    s = cb.find_sql("정지", "c")
    assert "information_schema.volumes" in s and "v.volume_catalog = 'c'" in s and "UNION ALL" in s
    assert cb.asset_kind("VOLUME") == "volume" and cb.asset_kind("VIEW") == "view"


def test_access_reason():
    assert cb.access_reason("PermissionDenied Catalog 'x' is not accessible in current workspace")["requestable"] is False
    assert cb.access_reason("[INSUFFICIENT_PERMISSIONS] does not have SELECT") == {"can_read": False, "requestable": True, "reason": "권한 없음"}
    assert cb.access_reason("timeout")["can_read"] is None


def test_handoff_pipeline_has_values_no_secrets(monkeypatch):
    monkeypatch.setattr(cn, "workspace_url", lambda p="": "https://ws" + p)
    h = cn.handoff_pipeline(cn.lfc_pipeline_body("p", "conn", ["s.t"], "cat", "sch"))
    assert h["link"].startswith("https://ws/pipelines") and ["연결", "conn"] in h["values"]
    assert "password" not in str(h).lower()


# ── 자격 증명 (UC 연결) ───────────────────────────────────────────────────────────
def test_credential_body_keeps_secret_out_of_meta(monkeypatch):
    monkeypatch.setattr(cn, "workspace_url", lambda p="": p)
    b = cn.CredentialIn(display_name="공공 포털 키", url="https://api.example.com/v1", secret="s3cret", per_minute=60, cache_minutes=10,
                        scope="team", team="품질팀", expires="2027-01-31")
    body = cn.credential_body("n", b)
    assert body["options"]["bearer_token"] == "s3cret" and body["connection_type"] == "HTTP"
    meta = cn.cred_meta(body["comment"])
    assert meta["limits"] == {"per_minute": 60, "cache_minutes": 10} and meta["team"] == "품질팀"
    assert "s3cret" not in body["comment"]
    with pytest.raises(Problem):
        cn.credential_body("n", cn.CredentialIn(display_name="xx", url="http://insecure", secret="a"))
    with pytest.raises(Problem):
        cn.credential_body("n", cn.CredentialIn(display_name="xx", url="https://a.b", auth="oauth"))


def test_cred_view_scope_and_test_sql():
    v = cn.cred_view({"name": "agt_zz_test_k_1", "type": "HTTP", "owner": "o@x", "comment": None, "options": {"host": "https://h"}},
                     "me@x", {"zz-test": "zz"})
    assert v["scope"] == "project" and v["project_key"] == "zz-test" and v["mine"] is False and v["source"] == "https://h"
    assert "http_request(conn => 'c'" in cn.test_sql("c", "HTTP") and "remote_query('c'" in cn.test_sql("c", "MYSQL")
    assert cn.test_sql("a'b", "HTTP").count("'") % 2 == 0


# ── 자격 증명 풀 ──────────────────────────────────────────────────────────────────
ACCS = [{"connection_name": "a", "per_minute": 2, "per_day": 5, "position": 0},
        {"connection_name": "b", "per_minute": 2, "per_day": 5, "position": 1}]


def test_pick_single_mode_uses_first_account_only():
    assert cn.pick_account(ACCS, {"a": (2, 2)}, mode="single", strategy="round_robin")["wait_s"] == 60  # no spill to b


def test_pick_round_robin_respects_limits_and_waits():
    assert cn.pick_account(ACCS, {"a": (1, 1)}, mode="pool", strategy="round_robin", last="a") == {"account": "b"}
    assert cn.pick_account(ACCS, {"a": (2, 2)}, mode="pool", strategy="round_robin", last="b") == {"account": "b"}
    assert cn.pick_account(ACCS, {"a": (2, 2), "b": (2, 2)}, mode="pool", strategy="round_robin")["wait_s"] == 60
    assert cn.pick_account(ACCS, {"a": (0, 5), "b": (0, 5)}, mode="pool", strategy="round_robin")["wait_s"] is None


def test_pick_most_remaining_and_paused():
    assert cn.pick_account(ACCS, {"a": (0, 1), "b": (0, 4)}, mode="pool", strategy="most_remaining") == {"account": "a"}
    paused = [ACCS[0] | {"paused": True}, ACCS[1]]
    assert cn.pick_account(paused, {}, mode="pool", strategy="round_robin") == {"account": "b"}
    assert "모두 중지" in cn.pick_account([ACCS[0] | {"paused": True}], {}, mode="pool", strategy="round_robin")["reason"]


def test_should_pause_on_block_or_warning():
    assert cn.should_pause(429) and cn.should_pause("403") and cn.should_pause(200, "unusual traffic")
    assert not cn.should_pause(200) and not cn.should_pause(None)


def test_fixed_connector_routes_win_over_connector_id():
    """GET /pools · /requests must not be read as a connector id (리뷰 5회차)."""
    from starlette.routing import Match

    get_routes = [r for r in cn.router.routes if "GET" in getattr(r, "methods", set())]

    def first(path):
        scope = {"type": "http", "path": path, "method": "GET"}
        return next(r.path for r in get_routes if r.matches(scope)[0] == Match.FULL)
    assert first("/api/connectors/pools") == "/api/connectors/pools"
    assert first("/api/connectors/requests") == "/api/connectors/requests"
    assert first("/api/connectors/confluence") == "/api/connectors/{connector_id}"
    assert first("/api/connectors/credentials/list") == "/api/connectors/credentials/list"
    paths = [r.path for r in get_routes]
    one_seg = [p for p in paths if p.count("/") == 3 and "{" not in p]
    assert all(paths.index(p) < paths.index("/api/connectors/{connector_id}") for p in one_seg)


def test_rls_migration_policies_cover_pool_tables():
    import importlib.util
    p = REPO / "packages/platform-core/src/platform_core/migrations/versions/connectors_0004_rls.py"
    spec = importlib.util.spec_from_file_location("m4", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    for t in ("pools", "pool_accounts", "pool_usage"):
        assert f"ALTER TABLE connectors.{t} ENABLE ROW LEVEL SECURITY" in m.DDL
    assert "current_user" in m.DDL and "FORCE" not in m.DDL  # shell (owner) keeps full access
    from platform_core import pools
    assert pools.PRINCIPALS.c.keys() == ["principal", "project_id", "added_by", "added_at"]


def test_announcements_active_window_audience_order():
    from backend.modules import announcements as an
    items = [{"id": "a", "starts": "2026-12-01", "audience": "all"}, {"id": "b", "starts": "2026-12-05", "audience": "all"},
             {"id": "c", "starts": "2026-11-01", "audience": "all", "pinned": True}, {"id": "d", "audience": "admin"},
             {"id": "e", "starts": "2027-01-01", "audience": "all"}, {"id": "f", "ends": "2026-12-01", "audience": "all"}]
    assert [i["id"] for i in an.active(items, "2026-12-10", {"all"})] == ["c", "b", "a"]
    assert "d" in [i["id"] for i in an.active(items, "2026-12-10", {"all", "admin"})]
