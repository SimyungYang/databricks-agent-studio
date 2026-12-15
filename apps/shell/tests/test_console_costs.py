"""과제 › 비용 — pure summary + live system-table queries on zz-test (AS_LIVE=1)."""

from __future__ import annotations

import os

import pytest

from backend.modules import console as C


def test_summarize_costs_window_month_and_groups():
    billing = [{"day": "2026-11-20", "product": "MODEL_SERVING", "usd": "5"},  # before window, before month
               {"day": "2026-12-01", "product": "MODEL_SERVING", "usd": "2.5"},
               {"day": "2026-12-09", "product": "MODEL_SERVING", "usd": "1.5"},
               {"day": "2026-12-09", "product": "JOBS", "usd": "1"}]
    gateway = [{"day": "2026-12-09", "model": "claude", "requester": "a@x.com", "agent": "faq", "requests": "3",
                "total_tokens": "300", "input_tokens": "200", "output_tokens": "100"},
               {"day": "2026-12-09", "model": "claude", "requester": "b@x.com", "agent": "", "requests": "1",
                "total_tokens": "50", "input_tokens": "40", "output_tokens": "10"}]
    out = C.summarize_costs(billing, gateway, days=14, today="2026-12-10",
                            budget={"monthly_usd": 10, "action": "alert", "applied": False})
    assert out["total_usd"] == 5.0 and out["month_to_date_usd"] == 5.0
    assert out["budget"]["used_pct"] == 50.0
    assert out["by_product"][0] == {"product": "MODEL_SERVING", "usd": 4.0}
    assert out["by_model"][0]["total_tokens"] == 350 and out["by_user"][0]["requester"] == "a@x.com"
    assert out["by_agent"] == [{"agent": "faq", "requests": 3, "total_tokens": 300, "input_tokens": 200,
                                "output_tokens": 100}]
    assert out["by_day"][-1] == {"day": "2026-12-09", "usd": 2.5, "total_tokens": 350}
    assert C.summarize_costs([], [], days=7, today="2026-12-10", budget=None)["budget"] is None


@pytest.mark.skipif(not os.environ.get("AS_LIVE"), reason="AS_LIVE=1 queries system tables for zz-test")
def test_cost_queries_run_on_system_tables():
    from databricks.sdk import WorkspaceClient

    from backend.modules.ops import _run_sql

    w = WorkspaceClient(profile=os.environ.get("AS_PROFILE", "DEFAULT"))
    wh = os.environ.get("AS_WAREHOUSE_ID", "0123456789abcdef")
    params = [{"name": "days", "value": "30"}, {"name": "tag", "value": C.COST_TAG}, {"name": "key", "value": "zz-test"},
              {"name": "svc", "value": "agent_studio.agt_zz_test.llm"}]
    billing = _run_sql(w, wh, C.BILLING_SQL, params)
    gateway = _run_sql(w, wh, C.GATEWAY_SQL, params)
    assert billing and {"day", "product", "usd"} <= set(billing[0])
    assert gateway and {"model", "requester", "total_tokens"} <= set(gateway[0])
    out = C.summarize_costs(billing, gateway, days=30, today=__import__("datetime").date.today().isoformat(), budget=None)
    assert out["total_usd"] > 0 and out["by_model"]


@pytest.mark.skipif(not os.environ.get("AS_LIVE"), reason="AS_LIVE=1 reads zz-test resources from the workspace")
def test_live_resources_zz_test():
    from databricks.sdk import WorkspaceClient

    items = C.live_resources(WorkspaceClient(profile=os.environ.get("AS_PROFILE", "DEFAULT")),
                             "agent_studio", "agt_zz_test", "zz-test")
    by = {(i["kind"], i["name"]): i for i in items}
    assert by[("group", "agt-zz-test-users")]["exists"] is True
    assert by[("schema", "agent_studio.agt_zz_test")]["exists"] is True
    assert by[("model_service", "agent_studio.agt_zz_test.llm")]["exists"] is True
    missing = C.live_resources(WorkspaceClient(profile=os.environ.get("AS_PROFILE", "DEFAULT")),
                               "agent_studio", "agt_no_such_proj", "no-such-proj")
    assert all(i["exists"] is False for i in missing), missing
