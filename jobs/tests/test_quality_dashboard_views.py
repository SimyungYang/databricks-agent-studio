"""Unit tests — jobs/quality_dashboard_views (dynamic view SQL for 현황 대시보드)."""

import importlib.util
from pathlib import Path

import pytest

P = Path(__file__).resolve().parents[1] / "quality_dashboard_views" / "main.py"
spec = importlib.util.spec_from_file_location("qdv_main", P)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_project_key_of_schema():
    assert m.project_key_of_schema("agt_demo_207c9e") == "demo-207c9e"
    assert m.project_key_of_schema("agt_hr_regs") == "hr-regs"


def test_trace_tables_skips_previews_and_other_schemas():
    rows = [("agt_hr_regs", "regs_helper_trace_unified"), ("agt_hr_regs", "regs_helper__preview_trace_unified"),
            ("agent_platform", "x_trace_unified"), ("agt_hr_regs", "regs_helper_otel_spans")]
    assert m.trace_tables(rows) == [("agt_hr_regs", "regs_helper_trace_unified")]


def test_member_filter_covers_three_roles_and_admin():
    f = m.member_filter("t.project_key", "admins")
    for r in ("-owners", "-developers", "-users"):
        assert r in f
    assert "is_member('admins')" in f


def test_build_five_views_with_row_filter_and_tag_key():
    sqls = m.build("cat", "agent_platform", "123", "admins", [("agt_hr_regs", "regs_helper_trace_unified")])
    assert len(sqls) == 5  # T190F2: + dash_guardrail_hits
    for v, s in zip(m.VIEWS, sqls):
        assert f"CREATE OR REPLACE VIEW cat.agent_platform.{v}" in s
        assert "is_account_group_member" in s
    assert "service_tags['agent_studio_project']" in sqls[0] and "workspace_id = '123'" in sqls[0]
    assert "u.custom_tags['agent_studio_project']" in sqls[1] and "system.billing.cost" in sqls[1]
    assert "'hr-regs' AS project_key" in sqls[2] and "cat.agt_hr_regs.regs_helper_trace_unified" in sqls[2]
    assert "explode(t.assessments)" in sqls[3]


def test_build_with_no_trace_tables_still_valid_shape():
    sqls = m.build("cat", "s", "1", "admins", [])
    assert "WHERE false" in sqls[2] and "WHERE false" in sqls[3]


def test_ident_rejects_injection():
    with pytest.raises(ValueError):
        m.build("cat; DROP", "s", "1", "admins", [])


def test_grants_only_when_asked_and_safe():
    assert m.grants("cat", "s", "") == []
    g = m.grants("cat", "s", "account users")
    assert len(g) == 5 and g[0] == "GRANT SELECT ON VIEW cat.s.dash_gateway_usage TO `account users`"
    with pytest.raises(ValueError):
        m.grants("cat", "s", "x`; DROP")
