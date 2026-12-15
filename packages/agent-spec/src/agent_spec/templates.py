"""Template fragments → Agent Spec drafts.

A template is a YAML file (``templates/<id>.yaml``) holding display metadata and a ``spec`` fragment
with ``{placeholders}``. The builder form only asks for name · prompt · skills; everything else comes
from the template and the project context.
"""

from __future__ import annotations

import copy
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class ProjectContext:
    key: str  # project key, e.g. "hr-onboarding"
    catalog: str  # e.g. agent_studio
    platform_schema: str  # e.g. agent_platform
    schema_prefix: str = "agt_"
    data_class: str = "internal"

    @property
    def schema(self) -> str:
        return f"{self.schema_prefix}{self.key.replace('-', '_')}"

    @property
    def model_service(self) -> str:
        return f"{self.catalog}.{self.schema}.llm"

    def group(self, role: str) -> str:
        return f"agt-{self.key}-{role}"

    def values(self) -> dict[str, str]:
        return {
            "catalog": self.catalog,
            "platform_schema": self.platform_schema,
            "project_key": self.key,
            "project_schema": self.schema,
            "model_service": self.model_service,
            "owners_group": self.group("owners"),
            "developers_group": self.group("developers"),
            "users_group": self.group("users"),
            "data_class": self.data_class,
        }


def _fill(node: Any, values: dict[str, str]) -> Any:
    if isinstance(node, str):
        out = node
        for k, v in values.items():
            out = out.replace("{" + k + "}", v)
        return out
    if isinstance(node, list):
        return [_fill(x, values) for x in node]
    if isinstance(node, dict):
        return {k: _fill(v, values) for k, v in node.items()}
    return node


def default_templates_dir() -> Path:
    env = os.environ.get("AS_TEMPLATES_DIR")
    if env:
        return Path(env)
    # repo layout: packages/agent-spec/src/agent_spec/templates.py → <root>/templates
    return Path(__file__).resolve().parents[4] / "templates"


def load_templates(directory: Path | None = None) -> dict[str, dict[str, Any]]:
    d = directory or default_templates_dir()
    out: dict[str, dict[str, Any]] = {}
    for p in sorted(d.glob("*.yaml")):
        doc = yaml.safe_load(p.read_text(encoding="utf-8"))
        if doc and doc.get("id"):
            out[doc["id"]] = doc
    return out


def build_spec(template: dict[str, Any], ctx: ProjectContext, *, name: str, display_name: str,
               prompt_text: str, skills: list[str] | None = None, description: str = "",
               version: str = "0.1.0") -> dict[str, Any]:
    """Return a raw spec dict (validate with ``validate_spec``)."""
    values = ctx.values()
    spec = _fill(copy.deepcopy(template["spec"]), values)
    spec.setdefault("model", {"service": ctx.model_service})
    spec["instructions"] = {"text": prompt_text}
    if skills is not None:
        spec["skills"] = [{"ref": _fill(s, values), "loading": "progressive"} for s in skills]
    return {
        "api_version": "agentstudio/v1",
        "kind": "Agent",
        "metadata": {
            "name": name,
            "display_name": display_name,
            "project": ctx.key,
            "version": version,
            "template": template["id"],
            "description": description or template.get("description", ""),
            "owner_group": ctx.group("owners"),
            "data_class": ctx.data_class,
            "language": template.get("language", "ko"),
        },
        "spec": spec,
    }
