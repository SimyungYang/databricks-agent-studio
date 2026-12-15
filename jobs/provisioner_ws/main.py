"""provisioner_ws — workspace provisioner job for one project (serverless Python task).

Parameters (job parameters → argv): --root --project_key --owner_email --data_class --model --catalog
--schema_prefix. Prints ``AGENT_STUDIO_RESULT=<json>``; the shell app records it in Lakebase.
"""

import argparse
import logging
import sys


def _paths(root: str) -> None:
    for p in ("packages/provisioner/src", "packages/platform-core/src"):
        sys.path.insert(0, f"{root.rstrip('/')}/{p}")


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--project_key", required=True)
    ap.add_argument("--owner_email", required=True)
    ap.add_argument("--data_class", default="internal")
    ap.add_argument("--model", default="system.ai.claude-sonnet-5-5")
    ap.add_argument("--catalog", required=True)
    ap.add_argument("--schema_prefix", default="agt_")
    ap.add_argument("--members_json", default="[]", help='[["a@x.com","developers"], …]')
    ap.add_argument("--rate_limits_json", default="", help='"" = keep · [{"key":"RATE_LIMIT_KEY_USER_DEFAULT",…}]')
    ap.add_argument("--policy_json", default="", help='"" = keep · {"tier": {...}, "budget": {...}, "dept": "..."}')
    a = ap.parse_args(argv)
    _paths(a.root)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    from databricks.sdk import WorkspaceClient
    from platform_core.jobs import emit_result
    from provisioner.run import ProjectRequest, provision

    import json

    members = tuple((m[0], m[1]) for m in json.loads(a.members_json or "[]"))
    pj = json.loads(a.policy_json) if a.policy_json.strip() else {}
    req = ProjectRequest(key=a.project_key, owner_email=a.owner_email, data_class=a.data_class, model=a.model,
                         catalog=a.catalog, schema_prefix=a.schema_prefix, members=members,
                         rate_limits=tuple(json.loads(a.rate_limits_json)) if a.rate_limits_json.strip() else None,
                         tier=pj.get("tier"), budget=pj.get("budget"),
                         dept=(pj.get("dept") or None),  # dept rides in policy_json (no new job parameter)
                         # T190B2 approval values · per-service config ride in policy_json too
                         profile=pj.get("profile") or None, guard_set=pj.get("guard_set"),
                         conditions=pj.get("conditions") or None, services=pj.get("services") or None,
                         shell_sp=pj.get("shell_sp") or None)
    try:
        result = provision(WorkspaceClient(), req)
        result["ok"] = True
    except Exception as e:  # report a structured failure, then fail the run
        emit_result({"ok": False, "error": f"{type(e).__name__}: {str(e)[:1500]}"})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    main(sys.argv[1:])
