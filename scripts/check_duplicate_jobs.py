"""After every bundle deploy: fail if two jobs share a name (DAB state split → silent duplicates)."""

import json
import subprocess
import sys

CLI = "databricks"


def main(profile: str = "DEFAULT") -> int:
    out = subprocess.run([CLI, "jobs", "list", "-o", "json", "-p", profile], check=True,
                         capture_output=True, text=True).stdout
    d = json.loads(out)
    jobs = d.get("jobs", []) if isinstance(d, dict) else d
    seen: dict[str, list] = {}
    for j in jobs:
        seen.setdefault((j.get("settings", {}) or {}).get("name", "?"), []).append(j.get("job_id"))
    dup = {k: v for k, v in seen.items() if len(v) > 1}
    print("Duplicate names:", len(dup))
    for k, v in dup.items():
        print(" ", k, v)
    return 1 if dup else 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
