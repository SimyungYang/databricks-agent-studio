"""quality_dashboard_views — (re)create the 현황 대시보드 dynamic views (docs/impl-v3-f.md 1장).

Five views in ``<catalog>.<schema>`` (default ``agent_platform``), owned by whoever runs this (= the shell SP in
production — lead approval). Users get SELECT on the views only; every view filters rows to the projects the
reader belongs to (``agt-<key>-owners|developers|users`` account groups) or the workspace ``admins`` group.

1 dash_gateway_usage  system.ai_gateway.usage, project model services ``<catalog>.agt_<key>.*`` of this workspace
2 dash_model_cost     system.billing.usage ⋈ system.billing.cost on the same services (effective + list USD)
3 dash_traces         UNION of the per-agent UC trace tables ``agt_*.<agent>_trace_unified`` (preview tables skipped)
4 dash_assessments    the same tables' ``assessments`` exploded (feedback · judge results)
5 dash_guardrail_hits Unity AI Gateway guardrail decisions that changed a request (deny · transformed · failed) —
                      system.ai_gateway.usage ``model_metadata.gateway_feature_results.service_policies``

Optional Genie space (``--genie_title``) over the five views — 요약 · 이유 = Genie (리드 결정 2026-12-16). Genie runs
the reader's own permissions, so the same row filter applies. Created once, then updated in place (``--genie_space_id``).

The trace UNION is generated from information_schema at run time → re-run after a new agent is published.

Parameters: --catalog --schema --workspace_id (empty = this one) --warehouse_id --admin_group --grant_to --dry_run
            --genie_title --genie_space_id --genie_grant (group with CAN_RUN, e.g. "users")
→ last line ``AGENT_STUDIO_RESULT=<json>``: {"ok", "views": [...], "trace_tables": n, "genie": {space_id, action, url}}
"""

from __future__ import annotations

import argparse
import json
import re
import sys

TAG = "agent_studio_project"  # service tag = project key (same key as tracks B · H); name-derived key as fallback
VIEWS = ("dash_gateway_usage", "dash_model_cost", "dash_traces", "dash_assessments", "dash_guardrail_hits")
GUARD_HIT = ("deny", "transformed", "failed")  # allow = nothing happened
# MCP · 도구 호출 = Unity AI Gateway MCP 서비스의 tools/call 만 (docs/gateway-tools-mapping.md — 403 차단 · 429 한도 따로)
MCP_CALL = "service_type = 'MCP_SERVICE' AND mcp_metadata.json_rpc_method = 'tools/call'"
_IDENT = re.compile(r"^[A-Za-z0-9_]+$")


def ident(s: str) -> str:
    if not _IDENT.match(s or ""):
        raise ValueError(f"bad identifier: {s!r}")
    return s


def project_key_of_schema(schema: str) -> str:
    """``agt_demo_207c9e`` → ``demo-207c9e`` (project keys are lowercase + hyphen, schemas use underscores)."""
    return schema[4:].replace("_", "-") if schema.startswith("agt_") else schema


def member_filter(key_expr: str, admin_group: str) -> str:
    """Row filter evaluated for the *reader* (dynamic view)."""
    g = admin_group.replace("'", "")
    return (f"(is_member('{g}') OR is_account_group_member(concat('agt-', {key_expr}, '-owners')) "
            f"OR is_account_group_member(concat('agt-', {key_expr}, '-developers')) "
            f"OR is_account_group_member(concat('agt-', {key_expr}, '-users')))")


def _key_from_service(col: str, catalog: str) -> str:
    return f"replace(regexp_extract({col}, '^{ident(catalog)}\\\\.agt_([a-z0-9_]+)\\\\.', 1), '_', '-')"


def gateway_usage_sql(catalog: str, schema: str, workspace_id: str, admin_group: str) -> str:
    svc = "coalesce(service_name, endpoint_name)"
    key = f"coalesce(nullif(service_tags['{TAG}'], ''), nullif(endpoint_tags['{TAG}'], ''), {_key_from_service(svc, catalog)})"
    return f"""CREATE OR REPLACE VIEW {ident(catalog)}.{ident(schema)}.dash_gateway_usage
COMMENT 'Agent Studio 현황 대시보드 — 과제 모델 서비스 사용량 (system.ai_gateway.usage). 보는 사람의 과제만.'
AS SELECT * FROM (
  SELECT date(event_time) AS day, {key} AS project_key, {svc} AS service_name, service_type,
         destination_model AS model, requester, request_tags['agent_studio_agent'] AS agent,
         count(*) AS requests, sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
         sum(total_tokens) AS total_tokens, count_if(status_code >= 400) AS errors, count_if(status_code = 429) AS throttled,
         count_if({MCP_CALL}) AS tool_calls, count_if({MCP_CALL} AND status_code = 403) AS tool_blocked,
         count_if({MCP_CALL} AND status_code = 429) AS tool_limited
  FROM system.ai_gateway.usage
  WHERE workspace_id = '{ident(workspace_id)}' AND {svc} LIKE '{ident(catalog)}.agt\\_%'
  GROUP BY ALL
) u WHERE {member_filter('u.project_key', admin_group)}"""


def model_cost_sql(catalog: str, schema: str, workspace_id: str, admin_group: str) -> str:
    ep = "u.usage_metadata.ai_gateway.endpoint_name"
    key = f"coalesce(nullif(u.custom_tags['{TAG}'], ''), {_key_from_service(ep, catalog)})"
    return f"""CREATE OR REPLACE VIEW {ident(catalog)}.{ident(schema)}.dash_model_cost
COMMENT 'Agent Studio 현황 대시보드 — 과제 모델 서비스 비용 (system.billing.usage + system.billing.cost, USD). 보는 사람의 과제만.'
AS SELECT * FROM (
  SELECT u.usage_date AS day, {key} AS project_key, {ep} AS service_name, u.sku_name,
         sum(u.usage_quantity) AS dbu, sum(c.list_cost) AS list_usd, sum(c.effective_cost) AS effective_usd
  FROM system.billing.usage u
  LEFT JOIN system.billing.cost c ON c.related_usage_record_id = u.record_id
  WHERE u.workspace_id = '{ident(workspace_id)}' AND {ep} LIKE '{ident(catalog)}.agt\\_%'
  GROUP BY ALL
) c WHERE {member_filter('c.project_key', admin_group)}"""


def guardrail_hits_sql(catalog: str, schema: str, workspace_id: str, admin_group: str) -> str:
    """One row per guardrail decision that changed (or failed on) a request of a project model service."""
    svc = "coalesce(service_name, endpoint_name)"
    key = f"coalesce(nullif(service_tags['{TAG}'], ''), nullif(endpoint_tags['{TAG}'], ''), {_key_from_service(svc, catalog)})"
    hits = ", ".join(f"'{d}'" for d in GUARD_HIT)
    return f"""CREATE OR REPLACE VIEW {ident(catalog)}.{ident(schema)}.dash_guardrail_hits
COMMENT 'Agent Studio 현황 대시보드 — Unity AI Gateway 가드레일이 막거나 바꾼 요청 (system.ai_gateway.usage). 보는 사람의 과제만.'
AS SELECT * FROM (
  SELECT event_time, date(event_time) AS day, request_id, {key} AS project_key, {svc} AS service_name,
         destination_model AS model, requester, request_tags['agent_studio_agent'] AS agent,
         request_tags['agent_studio_channel'] AS channel, p.name AS policy, p.phase AS phase, p.decision AS decision,
         p.reason AS reason, status_code
  FROM system.ai_gateway.usage
  LATERAL VIEW explode(model_metadata.gateway_feature_results.service_policies) x AS p
  WHERE workspace_id = '{ident(workspace_id)}' AND {svc} LIKE '{ident(catalog)}.agt\\_%' AND p.decision IN ({hits})
) g WHERE {member_filter('g.project_key', admin_group)}"""


def _trace_select(catalog: str, schema: str, table: str) -> str:
    return (f"SELECT trace_id, request_time, state, execution_duration_ms, tags, trace_metadata, assessments, "
            f"'{project_key_of_schema(schema)}' AS project_key, '{table[:-len('_trace_unified')]}' AS table_agent "
            f"FROM {ident(catalog)}.{ident(schema)}.{ident(table)}")


def traces_sql(catalog: str, schema: str, tables: list[tuple[str, str]], admin_group: str) -> str:
    src = "\n  UNION ALL ".join(_trace_select(catalog, s, t) for s, t in tables) or \
        ("SELECT CAST(NULL AS STRING) trace_id, CAST(NULL AS TIMESTAMP) request_time, CAST(NULL AS STRING) state, "
         "CAST(NULL AS DOUBLE) execution_duration_ms, CAST(NULL AS MAP<STRING,STRING>) tags, NULL trace_metadata, NULL assessments, "
         "CAST(NULL AS STRING) project_key, CAST(NULL AS STRING) table_agent WHERE false")
    return f"""CREATE OR REPLACE VIEW {ident(catalog)}.{ident(schema)}.dash_traces
COMMENT 'Agent Studio 현황 대시보드 — 에이전트 트레이스 (UC 트레이스 표 모음). 보는 사람의 과제만.'
AS SELECT trace_id, request_time, date(request_time) AS day, project_key,
       coalesce(tags['agent_studio.agent'], replace(table_agent, '_', '-')) AS agent,
       tags['agent_studio.version'] AS version, tags['agent_studio.channel'] AS channel,
       tags['agent_studio.stage'] AS stage, coalesce(variant_get(trace_metadata, '$["mlflow.trace.user"]', 'string'), tags['mlflow.user']) AS user_id, state,
       CAST(execution_duration_ms AS BIGINT) AS duration_ms
FROM (
  {src}
) t WHERE {member_filter('t.project_key', admin_group)}"""


def assessments_sql(catalog: str, schema: str, tables: list[tuple[str, str]], admin_group: str) -> str:
    src = "\n  UNION ALL ".join(_trace_select(catalog, s, t) for s, t in tables) or \
        "SELECT NULL trace_id, NULL request_time, NULL state, NULL execution_duration_ms, NULL tags, NULL trace_metadata, " \
        "NULL assessments, NULL project_key, NULL table_agent WHERE false"
    return f"""CREATE OR REPLACE VIEW {ident(catalog)}.{ident(schema)}.dash_assessments
COMMENT 'Agent Studio 현황 대시보드 — 트레이스 피드백 · 판정 (UC 트레이스 표 assessments). 보는 사람의 과제만.'
AS SELECT t.trace_id, coalesce(a.create_time, t.request_time) AS time, date(coalesce(a.create_time, t.request_time)) AS day,
       t.project_key, coalesce(t.tags['agent_studio.agent'], replace(t.table_agent, '_', '-')) AS agent,
       t.tags['agent_studio.channel'] AS channel, a.assessment_name AS name, a.source.source_type AS source_type,
       CASE WHEN lower(trim(both '"' FROM a.feedback.value)) IN ('true', 'yes', 'pass') THEN true
            WHEN lower(trim(both '"' FROM a.feedback.value)) IN ('false', 'no', 'fail') THEN false END AS value_bool,
       try_cast(a.feedback.value AS DOUBLE) AS value_num
FROM (
  {src}
) t LATERAL VIEW explode(t.assessments) x AS a
WHERE a.feedback IS NOT NULL AND {member_filter('t.project_key', admin_group)}"""


def trace_tables(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """information_schema rows → (schema, table) of published agents' unified trace tables (previews skipped)."""
    return sorted((s, t) for s, t in rows
                  if s.startswith("agt_") and t.endswith("_trace_unified") and "__preview" not in t)


def build(catalog: str, schema: str, workspace_id: str, admin_group: str, tables: list[tuple[str, str]]) -> list[str]:
    return [gateway_usage_sql(catalog, schema, workspace_id, admin_group),
            model_cost_sql(catalog, schema, workspace_id, admin_group),
            traces_sql(catalog, schema, tables, admin_group),
            assessments_sql(catalog, schema, tables, admin_group),
            guardrail_hits_sql(catalog, schema, workspace_id, admin_group)]


def grants(catalog: str, schema: str, principal: str) -> list[str]:
    p = (principal or "").strip()
    if not p:
        return []
    if not re.match(r"^[A-Za-z0-9 _.@-]+$", p):
        raise ValueError(f"bad principal: {p!r}")
    return [f"GRANT SELECT ON VIEW {ident(catalog)}.{ident(schema)}.{v} TO `{p}`" for v in VIEWS]


GENIE_TEXT = """Agent Studio 현황 — 과제 · 에이전트별 사용량 · 비용 · 품질 · 가드레일을 묻는 곳입니다.
- 한국어로 답한다. 금액은 USD, 기본은 할인 반영 금액(effective_usd), 목록가(list_usd)는 물을 때만.
- 과제 = project_key, 에이전트 = agent, 모델 서비스 = service_name. agent 가 비어 있으면 '에이전트 태그 없음'.
- 만족도 = dash_assessments 의 source_type = 'HUMAN' AND name = 'user_feedback' 의 value_bool 비율.
- 운영 채점 = source_type IN ('LLM_JUDGE', 'CODE') 의 value_bool(또는 value_num) 평균.
- 가드레일 걸림 = dash_guardrail_hits 행 수 (decision: deny = 막음, transformed = 가림 · 바꿈, failed = 검사 실패).
- 이유를 물으면 숫자를 먼저 보이고, 늘거나 준 과제 · 모델 · 날짜를 짚는다. 추측은 추측이라고 쓴다."""
GENIE_SAMPLES = ("이번 달 모델 비용이 지난달보다 늘어난 과제와 이유는?", "지난주보다 품질 점수가 떨어진 에이전트는?",
                 "최근 7일 가드레일에 가장 많이 걸린 과제와 가드레일은?", "모델별 호출 수와 토큰을 30일 기준으로 보여 줘")


def _hid(*parts: str) -> str:
    import hashlib

    return hashlib.md5("\x1f".join(parts).encode()).hexdigest()


def genie_space(catalog: str, schema: str) -> dict:
    """serialized_space v2 over the five views (sorted id arrays — same shape as jobs/data_genie_builder)."""
    return {"version": 2,
            "data_sources": {"tables": [{"identifier": f"{ident(catalog)}.{ident(schema)}.{v}"} for v in sorted(VIEWS)]},
            "config": {"sample_questions": sorted([{"id": _hid("sample", q), "question": [q]} for q in GENIE_SAMPLES],
                                                  key=lambda x: x["id"])},
            "instructions": {"text_instructions": [{"id": _hid("text", "main"), "content": [GENIE_TEXT]}]}}


def upsert_genie(w, *, title: str, space_id: str, warehouse_id: str, catalog: str, schema: str, grant: str) -> dict:
    body = {"title": title[:200], "warehouse_id": warehouse_id,
            "description": "Agent Studio 현황 대시보드 원천(동적 뷰 5개) 위 Genie — 보는 사람의 과제 행만 보입니다.",
            "serialized_space": json.dumps(genie_space(catalog, schema), ensure_ascii=False)}
    if space_id:
        w.api_client.do("PATCH", f"/api/2.0/genie/spaces/{space_id}", body=body)
        action = "updated"
    else:
        space_id = w.api_client.do("POST", "/api/2.0/genie/spaces", body=body)["space_id"]
        action = "created"
    g = (grant or "").strip()
    if g:
        if not re.match(r"^[A-Za-z0-9 _.@-]+$", g):
            raise ValueError(f"bad group: {g!r}")
        w.api_client.do("PATCH", f"/api/2.0/permissions/genie/{space_id}",
                        body={"access_control_list": [{"group_name": g, "permission_level": "CAN_RUN"}]})
    return {"space_id": space_id, "action": action, "url": f"{w.config.host.rstrip('/')}/genie/rooms/{space_id}"}


def _run(w, warehouse_id: str, sql: str) -> list[list]:
    import time

    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=warehouse_id, wait_timeout="50s")
    while r.status.state.value in ("PENDING", "RUNNING"):
        time.sleep(2)
        r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"{r.status.state.value}: {getattr(r.status.error, 'message', '')}")
    return (r.result.data_array if r.result else None) or []


def main(argv: list[str] | None = None) -> dict:
    p = argparse.ArgumentParser()
    p.add_argument("--catalog", required=True)
    p.add_argument("--schema", default="agent_platform")
    p.add_argument("--workspace_id", default="")  # empty = this workspace
    p.add_argument("--warehouse_id", required=True)
    p.add_argument("--admin_group", default="admins")
    p.add_argument("--grant_to", default="")  # e.g. "account users" — SELECT on the 4 views (rows are filtered anyway)
    p.add_argument("--dry_run", default="false")
    p.add_argument("--genie_title", default="")  # e.g. "Agent Studio 현황" — empty = no Genie space
    p.add_argument("--genie_space_id", default="")  # update this space in place
    p.add_argument("--genie_grant", default="")  # e.g. "users" — CAN_RUN
    a = p.parse_args(argv)
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient()
    a.workspace_id = a.workspace_id or str(w.get_workspace_id())
    rows = _run(w, a.warehouse_id, f"SELECT table_schema, table_name FROM {ident(a.catalog)}.information_schema.tables "
                                   "WHERE table_schema LIKE 'agt\\_%' AND table_name LIKE '%\\_trace\\_unified'")
    tables = trace_tables([(r[0], r[1]) for r in rows])
    stmts = build(a.catalog, a.schema, a.workspace_id, a.admin_group, tables) + grants(a.catalog, a.schema, a.grant_to)
    if a.dry_run.lower() != "true":
        for s in stmts:
            _run(w, a.warehouse_id, s)
    out = {"ok": True, "views": [f"{a.catalog}.{a.schema}.{v}" for v in VIEWS], "trace_tables": len(tables),
           "dry_run": a.dry_run.lower() == "true"}
    if a.dry_run.lower() == "true":
        out["sql"] = stmts
        if a.genie_title:
            out["genie_space"] = genie_space(a.catalog, a.schema)
    elif a.genie_title:
        out["genie"] = upsert_genie(w, title=a.genie_title, space_id=a.genie_space_id, warehouse_id=a.warehouse_id,
                                    catalog=a.catalog, schema=a.schema, grant=a.genie_grant)
    print("AGENT_STUDIO_RESULT=" + json.dumps(out, ensure_ascii=False))
    return out


if __name__ == "__main__":
    main(sys.argv[1:])
