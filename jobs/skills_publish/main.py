"""skills_publish — publish one frozen, certified skill version as a Unity Catalog Skill.

Steps (POC-24, UC Skills is the original):
  0 decode the version files (payload_0..4 — zlib + base64 JSON, same encoding as the shell)
  1 re-lint (name = folder, description bytes, standard keys, string metadata) + content hash check
  2 UC Skill create (exists → reuse) → upload every file → finalize → read SKILL.md back and compare
  3 grants: READ_VOLUME on the skill to the reader groups + runtime SP (USE CATALOG/SCHEMA come from the
    project provisioning)
  4 Volume mirror (platform schema only — the runtime's Files API fallback)
  5 Skills MCP check: ``tools/list`` on ``/ai-gateway/skills/?schema=<c>.<s>`` lists ``skill_<full name>``
  → last line ``AGENT_STUDIO_RESULT=<json>``; the shell's reconciler marks the version published.

Parameters: --root --catalog --schema --name --content_hash --payload_0..4 --readers --runtime_app
--platform_schema
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import sys
import tempfile
import zlib
from pathlib import Path

log = logging.getLogger("skills_publish")
PAYLOAD_PARAMS = 5


def _paths(root: str) -> None:
    for p in ("packages/provisioner/src", "packages/platform-core/src"):
        sys.path.insert(0, f"{root.rstrip('/')}/{p}")


def decode_payload(params: dict[str, str]) -> dict:
    raw = "".join(params.get(f"payload_{i}") or "" for i in range(PAYLOAD_PARAMS))
    return json.loads(zlib.decompress(base64.b64decode(raw)).decode("utf-8"))


def content_hash(files: dict[str, str]) -> str:
    """Same as the shell's ``skills.content_hash`` (path NUL text NUL, sorted)."""
    h = hashlib.sha256()
    for p in sorted(files):
        h.update(p.encode())
        h.update(b"\0")
        h.update(files[p].encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


def write_bundle(files: dict[str, str], base: Path, name: str) -> Path:
    d = base / name
    for rel, text in files.items():
        if rel.startswith("/") or ".." in rel.split("/"):
            raise ValueError(f"unsafe path: {rel}")
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return d


def mcp_tool_names(url: str, headers: dict[str, str], timeout: float = 60.0) -> list[str]:
    """MCP streamable HTTP: initialize → notifications/initialized → tools/list."""
    import requests

    h = {**headers, "Accept": "application/json, text/event-stream", "Content-Type": "application/json"}

    def post(body: dict, sid: str | None):
        r = requests.post(url, headers=dict(h, **({"Mcp-Session-Id": sid} if sid else {})), json=body, timeout=timeout)
        return r

    r = post({"jsonrpc": "2.0", "id": 1, "method": "initialize",
              "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                         "clientInfo": {"name": "agent-studio-skills-publish", "version": "0.1"}}}, None)
    r.raise_for_status()
    sid = r.headers.get("mcp-session-id")
    post({"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}, sid)
    r = post({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, sid)
    r.raise_for_status()
    msg = rpc_json(r.headers.get("content-type", ""), r.text)
    return [t.get("name") for t in (msg.get("result") or {}).get("tools", [])]


def rpc_json(ctype: str, text: str) -> dict:
    if "text/event-stream" in ctype:
        for line in text.splitlines():
            if line.startswith("data:"):
                try:
                    return json.loads(line[5:].strip())
                except json.JSONDecodeError:
                    continue
        return {}
    return json.loads(text or "{}")


def _runtime_sp(w, app: str) -> str | None:
    if not app:
        return None
    try:
        return w.apps.get(app).service_principal_client_id
    except Exception as e:  # noqa: BLE001
        log.warning("app %s not found: %s", app, type(e).__name__)
        return None


def main(argv=None) -> dict:
    ap = argparse.ArgumentParser()
    for k in ("root", "catalog", "schema", "name", "content_hash"):
        ap.add_argument(f"--{k}", required=True)
    for i in range(PAYLOAD_PARAMS):
        ap.add_argument(f"--payload_{i}", default="")
    ap.add_argument("--readers", default="")
    ap.add_argument("--runtime_app", default="")
    ap.add_argument("--platform_schema", default="agent_platform")
    a = ap.parse_args(argv)
    _paths(a.root)
    from databricks.sdk import WorkspaceClient

    from platform_core.jobs import emit_result
    from provisioner import ensure, skills

    w = WorkspaceClient()
    full = f"{a.catalog}.{a.schema}.{a.name}"
    steps: list[dict] = []
    try:
        payload = decode_payload({f"payload_{i}": getattr(a, f"payload_{i}") for i in range(PAYLOAD_PARAMS)})
        files: dict[str, str] = payload["files"]
        got_hash = content_hash(files)
        if got_hash != a.content_hash or payload.get("content_hash") not in (None, a.content_hash):
            raise ValueError("content hash mismatch — the shell sent a different version than it froze")
        with tempfile.TemporaryDirectory() as tmp:
            bundle = skills.lint(write_bundle(files, Path(tmp), a.name))
        steps.append({"step": "lint", "files": len(files)})

        uc = skills.publish_uc(w, a.catalog, a.schema, bundle)
        if not uc.get("verified"):
            raise RuntimeError("SKILL.md read back differs from what was uploaded")
        steps.append({"step": "uc_skill", "created": uc["created"], "verified": True})

        readers = [r.strip() for r in a.readers.split(",") if r.strip()]
        sp = _runtime_sp(w, a.runtime_app)
        granted = []
        for principal in readers + ([sp] if sp else []):
            o = ensure.ensure_grants(w, "skill", full, principal, ["READ_VOLUME"])
            granted.append({"principal": principal, "action": o.action})
        steps.append({"step": "grants", "granted": granted})

        mirror = None
        if a.schema == a.platform_schema:
            mirror = skills.publish_volume_mirror(w, f"/Volumes/{a.catalog}/{a.schema}/skills", bundle)
            steps.append({"step": "mirror", "path": mirror})

        names: list[str] = []
        mcp_err = None
        try:
            names = mcp_tool_names(f"{w.config.host.rstrip('/')}/ai-gateway/skills/?schema={a.catalog}.{a.schema}",
                                   w.config.authenticate())
        except Exception as e:  # noqa: BLE001 — published; the MCP check is reported, not fatal
            mcp_err = f"{type(e).__name__}: {str(e)[:300]}"
        visible = f"skill_{full}" in names
        steps.append({"step": "skills_mcp", "visible": visible, "error": mcp_err})
        result = {"ok": True, "uc_name": full, "created": uc["created"], "verified": True, "content_hash": got_hash,
                  "files": sorted(files), "mcp_visible": visible, "mcp_error": mcp_err, "mirror": mirror,
                  "grants": granted, "steps": steps}
    except Exception as e:
        emit_result({"ok": False, "uc_name": full, "error": f"{type(e).__name__}: {str(e)[:1500]}", "steps": steps})
        raise
    emit_result(result)
    return result


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    main(sys.argv[1:])
