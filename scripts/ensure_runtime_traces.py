"""Shared runtime → UC traces (설계 결정 트레이스 저장 위치 · 리드 결정 2026-12-16 · T190D2).

One UC trace location per runtime (mlflow routes to UC only through the process-wide active experiment): an experiment
bound to ``<catalog>.<schema>`` with table prefix = runtime id; agents · projects are told apart by trace tags
(``agent_studio.agent`` · ``agent_studio.project`` · ``agent_studio.version`` · ``agent_studio.channel``).

Steps (idempotent):
  1 experiment ``/Shared/agent-studio/runtime/<runtime>-uc`` bound to UC (created once — the binding is fixed at creation)
  2 GRANTs (needs approval — 앱 SP 권한): runtime app SP  USE CATALOG · USE SCHEMA · MODIFY + SELECT on the 4 tables;
    shell app SP SELECT on the 4 tables (품질 · 관측 · 대시보드); runtime SP CAN_EDIT on the experiment
  3 prints the app.yaml line for the runtime: ``AS_TRACE_EXPERIMENT_ID=<id>``

  .venv311/bin/python scripts/ensure_runtime_traces.py --profile <your-profile>            # dry run: plan + SQL only
  .venv311/bin/python scripts/ensure_runtime_traces.py --profile <your-profile> --apply    # create + grant

Docs: MLflow traces in Unity Catalog (set_experiment(trace_location=UnityCatalog(...)), tables
``<prefix>_otel_spans · _otel_logs · _otel_annotations · _otel_metrics``, MODIFY + SELECT per table).
"""

from __future__ import annotations

import argparse
import json
import os
import re


def prefix_of(runtime_id: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", runtime_id.lower())


def tables(catalog: str, schema: str, prefix: str) -> list[str]:
    return [f"{catalog}.{schema}.{prefix}_{t}" for t in ("otel_spans", "otel_logs", "otel_annotations", "otel_metrics")]


def grant_sql(catalog: str, schema: str, prefix: str, runtime_sp: str | None, shell_sp: str | None) -> list[str]:
    out = []
    if runtime_sp:
        out += [f"GRANT USE CATALOG ON CATALOG `{catalog}` TO `{runtime_sp}`",
                f"GRANT USE SCHEMA ON SCHEMA `{catalog}`.`{schema}` TO `{runtime_sp}`"]
        out += [f"GRANT MODIFY, SELECT ON TABLE {t} TO `{runtime_sp}`" for t in tables(catalog, schema, prefix)]
    if shell_sp:
        out += [f"GRANT SELECT ON TABLE {t} TO `{shell_sp}`" for t in tables(catalog, schema, prefix)]
    return out


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=os.environ.get("DATABRICKS_CONFIG_PROFILE", "DEFAULT"))
    ap.add_argument("--catalog", default="agent_studio")
    ap.add_argument("--schema", default="agent_platform")
    ap.add_argument("--runtime_id", default="rt-std-a")
    ap.add_argument("--runtime_app", default="agent-bricks-agent-studio-rt")
    ap.add_argument("--shell_app", default="agent-studio-shell")
    ap.add_argument("--warehouse_id", default=os.environ.get("MLFLOW_TRACING_SQL_WAREHOUSE_ID", ""))
    ap.add_argument("--apply", action="store_true")
    a = ap.parse_args(argv)
    os.environ["DATABRICKS_CONFIG_PROFILE"] = a.profile
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=a.profile)
    sp = lambda app: getattr(w.apps.get(app), "service_principal_client_id", None)  # noqa: E731
    runtime_sp, shell_sp = sp(a.runtime_app), sp(a.shell_app)
    prefix = prefix_of(a.runtime_id)
    path = f"/Shared/agent-studio/runtime/{a.runtime_id}-uc"
    out = {"experiment": path, "location": f"{a.catalog}.{a.schema}", "table_prefix": prefix,
           "tables": tables(a.catalog, a.schema, prefix), "runtime_sp": runtime_sp, "shell_sp": shell_sp,
           "grants": grant_sql(a.catalog, a.schema, prefix, runtime_sp, shell_sp), "applied": False}
    if a.apply:
        import mlflow
        from mlflow.entities.trace_location import UnityCatalog

        if a.warehouse_id:
            os.environ["MLFLOW_TRACING_SQL_WAREHOUSE_ID"] = a.warehouse_id
        mlflow.set_tracking_uri(f"databricks://{a.profile}")
        w.workspace.mkdirs("/Shared/agent-studio/runtime")
        exp = mlflow.get_experiment_by_name(path) or mlflow.set_experiment(
            experiment_name=path, trace_location=UnityCatalog(catalog_name=a.catalog, schema_name=a.schema, table_prefix=prefix))
        out["experiment_id"] = exp.experiment_id
        if a.warehouse_id:
            for s in out["grants"]:
                r = w.statement_execution.execute_statement(statement=s, warehouse_id=a.warehouse_id, wait_timeout="30s")
                if r.status.state.value != "SUCCEEDED":
                    raise RuntimeError(f"{s}: {getattr(r.status.error, 'message', '')}")
        if runtime_sp:
            from databricks.sdk.service.ml import ExperimentAccessControlRequest as R
            from databricks.sdk.service.ml import ExperimentPermissionLevel as L

            w.experiments.update_permissions(exp.experiment_id, access_control_list=[
                R(service_principal_name=runtime_sp, permission_level=L.CAN_EDIT)])
        out["applied"] = True
        out["app_yaml"] = f"- name: AS_TRACE_EXPERIMENT_ID\n  value: '{exp.experiment_id}'"
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    main()
