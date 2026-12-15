"""One-time, idempotent platform bootstrap (run by a workspace admin before the slice).

- UC schema <catalog>.agent_platform + volumes placements · skills · artifacts
- Standard skills from skills_std/ → UC Skills (3 steps) + Volume mirror
- READ grants for platform app service principals (shell · runtime) when the apps exist

Kept out of the bundle on purpose: platform data must survive `bundle destroy`, and the SDK path is
"find, create if missing" like the provisioner.

  DATABRICKS_CONFIG_PROFILE=<your-profile> .venv311/bin/python scripts/bootstrap_platform.py [--grants-only]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in ("packages/provisioner/src", "packages/platform-core/src"):
    sys.path.insert(0, str(ROOT / p))

from databricks.sdk import WorkspaceClient  # noqa: E402

from platform_core.config import Settings  # noqa: E402
from provisioner import ensure, skills  # noqa: E402

VOLUMES = ("placements", "skills", "artifacts")


def app_sp(w, name: str) -> str | None:
    try:
        return w.apps.get(name).service_principal_client_id
    except Exception:
        return None


def main(grants_only: bool = False) -> dict:
    s = Settings()
    w = WorkspaceClient()
    out: dict = {"schema": s.platform_schema_full, "steps": [], "skills": []}

    def step(o):
        out["steps"].append({"action": o.action, "kind": o.kind, "key": o.natural_key})

    if not grants_only:
        step(ensure.ensure_schema(w, s.catalog, s.platform_schema, "Agent Studio platform (skills · placements)",
                                  {"agent_platform": "true"}))
        for v in VOLUMES:
            step(ensure.ensure_volume(w, s.catalog, s.platform_schema, v, f"Agent Studio {v}"))
        for d in sorted((ROOT / "skills_std").iterdir()):
            if not (d / "SKILL.md").exists():
                continue
            b = skills.lint(d)
            rec = {"name": b.name, "hash": b.content_hash[:12]}
            try:
                rec["uc"] = skills.publish_uc(w, s.catalog, s.platform_schema, b)
            except Exception as e:  # UC Skills off → mirror only (plan 9.2 fallback)
                rec["uc_error"] = f"{type(e).__name__}: {str(e)[:300]}"
            rec["mirror"] = skills.publish_volume_mirror(w, s.skills_volume, b)
            out["skills"].append(rec)

    # platform app SPs: runtime reads placements + skills, shell reads skills
    rt, shell = app_sp(w, s.runtime_app), app_sp(w, "agent-studio-shell")
    for sp, vols in ((rt, ("placements", "skills")), (shell, ("skills", "placements"))):
        if not sp:
            continue
        step(ensure.ensure_grants(w, "catalog", s.catalog, sp, ["USE_CATALOG"]))
        step(ensure.ensure_grants(w, "schema", s.platform_schema_full, sp, ["USE_SCHEMA", "EXECUTE"]))
        for v in vols:
            step(ensure.ensure_grants(w, "volume", f"{s.platform_schema_full}.{v}", sp, ["READ_VOLUME"]))
        for b in out["skills"] or []:
            if b.get("uc"):
                step(ensure.ensure_grants(w, "skill", b["uc"]["uc_name"], sp, ["READ_VOLUME"]))
    out["runtime_sp"], out["shell_sp"] = rt, shell
    return out


if __name__ == "__main__":
    print(json.dumps(main("--grants-only" in sys.argv), ensure_ascii=False, indent=1))
