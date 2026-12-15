"""Dev helper: build the template spec for a project and run the agent_publish job (bypasses the shell).

  DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python scripts/publish_test_agent.py <project_key> <agent_name> [agent_id]
"""

import base64
import json
import os
import sys
import time

from databricks.sdk import WorkspaceClient

from agent_spec import ProjectContext, build_spec, load_templates, validate_spec
from platform_core.config import Settings
from platform_core.jobs import JobsGateway
from platform_core.util import uuid7


def main(project_key: str, agent_name: str, agent_id: str | None = None) -> dict:
    s = Settings()
    ctx = ProjectContext(key=project_key, catalog=s.catalog, platform_schema=s.platform_schema)
    t = load_templates()["business-data-assistant"]
    raw = build_spec(t, ctx, name=agent_name, display_name=f"{agent_name} (dev)", prompt_text=t["default_prompt"],
                     skills=t["default_skills"])
    if os.environ.get("AS_TEST_APPROVAL") == "1":  # HITL test agent: user-auth tool gated by a human decision
        raw["spec"]["tools"][0]["approval"] = "ask"
        raw["spec"]["tools"][0]["include_tools"] = ["genie_ask"]
    r = validate_spec(raw)
    assert r.ok, r.errors
    w = WorkspaceClient()
    job_id = next(j.job_id for j in w.jobs.list(name="agent-studio-agent-publish"))
    agent_id = agent_id or str(uuid7())
    g = JobsGateway(w)
    rid = g.run_now(job_id, {"spec_b64": base64.b64encode(json.dumps(r.spec).encode()).decode(),
                             "agent_id": agent_id, "agent_version_id": str(uuid7())})
    while (st := g.get(rid)).state not in ("succeeded", "failed"):
        time.sleep(10)
    out = {"agent_id": agent_id, "state": st.state, "result": st.result, "error": (st.error or "")[:1500]}
    with open(f"/tmp/as_publish_{agent_id}.json", "w") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({"agent_id": agent_id, "state": st.state, "error": out["error"][:500],
                      "experiment_id": (st.result or {}).get("experiment_id"),
                      "full": f"/tmp/as_publish_{agent_id}.json"}, ensure_ascii=False))
    return out


if __name__ == "__main__":
    main(*sys.argv[1:])
