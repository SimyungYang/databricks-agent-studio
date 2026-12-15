"""Standard skill publishing (plan 7.9 — skill_publish 3 steps) + Volume mirror fallback.

1. create  POST /api/2.1/unity-catalog/skills?parent=schemas/<c>.<s>&skill_id=<leaf>   (exists → reuse)
2. upload  PUT  /api/2.0/fs/files/Skills/<c>/<s>/<leaf>/<path>  for every bundle file
3. finalize POST /api/2.1/unity-catalog/skills/<c>.<s>.<leaf>/finalize
Mirror: /Volumes/<c>/<s>/skills/<leaf>/<path> — the harness reads either location (same loader).
"""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from databricks.sdk.errors import AlreadyExists, NotFound, ResourceAlreadyExists, ResourceDoesNotExist

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


@dataclass(frozen=True)
class SkillBundle:
    name: str
    description: str
    metadata: dict[str, str]
    files: dict[str, bytes]  # relative path → bytes

    @property
    def content_hash(self) -> str:
        h = hashlib.sha256()
        for p in sorted(self.files):
            h.update(p.encode())
            h.update(self.files[p])
        return h.hexdigest()


def parse_frontmatter(text: str) -> dict[str, Any]:
    if not text.startswith("---"):
        raise ValueError("SKILL.md must start with YAML frontmatter")
    _, fm, _body = text.split("---", 2)
    return yaml.safe_load(fm) or {}


def lint(bundle_dir: Path) -> SkillBundle:
    """Meta rules: name == folder, 1–64 chars, description 1–1024 bytes, metadata values are strings."""
    skill_md = bundle_dir / "SKILL.md"
    meta = parse_frontmatter(skill_md.read_text(encoding="utf-8"))
    name, desc = meta.get("name", ""), (meta.get("description") or "").strip()
    errors = []
    if name != bundle_dir.name:
        errors.append(f"name '{name}' must equal folder '{bundle_dir.name}'")
    if not NAME_RE.match(name or ""):
        errors.append("name must be 1-64 chars of lowercase letters, digits, hyphens")
    if not desc or len(desc.encode("utf-8")) > 1024:
        errors.append("description must be 1-1024 bytes")
    extra = set(meta) - {"name", "description", "metadata", "license", "allowed-tools", "compatibility"}
    if extra:
        errors.append(f"non-standard top-level keys: {sorted(extra)}")
    md = meta.get("metadata") or {}
    if any(not isinstance(v, str) for v in md.values()):
        errors.append("metadata values must be strings")
    if errors:
        raise ValueError("; ".join(errors))
    files = {str(p.relative_to(bundle_dir)): p.read_bytes() for p in sorted(bundle_dir.rglob("*")) if p.is_file()}
    return SkillBundle(name=name, description=desc, metadata=md, files=files)


def publish_uc(w, catalog: str, schema: str, b: SkillBundle) -> dict[str, Any]:
    full = f"{catalog}.{schema}.{b.name}"
    created = False
    try:
        w.api_client.do("POST", "/api/2.1/unity-catalog/skills",
                        query={"parent": f"schemas/{catalog}.{schema}", "skill_id": b.name}, body={})
        created = True
    except (AlreadyExists, ResourceAlreadyExists):
        pass
    for rel, data in b.files.items():
        w.files.upload(f"/Skills/{catalog}/{schema}/{b.name}/{rel}", io.BytesIO(data), overwrite=True)
    fin = w.api_client.do("POST", f"/api/2.1/unity-catalog/skills/{full}/finalize", body={})
    # re-verify: non-atomic update → read SKILL.md back and compare
    got = w.files.download(f"/Skills/{catalog}/{schema}/{b.name}/SKILL.md").contents.read()
    ok = got == b.files["SKILL.md"]
    return {"uc_name": full, "created": created, "verified": ok, "finalize": {
        k: fin.get(k) for k in ("name", "bundle_name", "description") if isinstance(fin, dict)}}


def publish_volume_mirror(w, volume_root: str, b: SkillBundle) -> str:
    base = f"{volume_root}/{b.name}"
    for rel, data in b.files.items():
        w.files.upload(f"{base}/{rel}", io.BytesIO(data), overwrite=True)
    return base


def read_skill_file(w, *, catalog: str, schema: str, name: str, rel: str = "SKILL.md",
                    mirror_root: str | None = None) -> str:
    """UC Skills location first, Volume mirror second."""
    paths = [f"/Skills/{catalog}/{schema}/{name}/{rel}"]
    if mirror_root:
        paths.append(f"{mirror_root}/{name}/{rel}")
    last: Exception | None = None
    for p in paths:
        try:
            return w.files.download(p).contents.read().decode("utf-8")
        except (NotFound, ResourceDoesNotExist) as e:
            last = e
        except Exception as e:  # permission or feature-off → try the mirror
            last = e
    raise LookupError(f"skill file not found: {name}/{rel} ({last})")
