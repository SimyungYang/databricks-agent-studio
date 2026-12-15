"""Per-agent app names (docs/impl-agent-apps.md 1장).

Agent Bricks CLI names apps ``agent-bricks-<deployment name>`` and app names cap at 30 characters, so the deployment
name is at most 17: the first 12 characters of the agent name + ``-`` + 4 hex of the agent id. Same agent → same app.
"""

from __future__ import annotations

import hashlib
import re

PREFIX = "agent-bricks-"
APP_NAME_MAX = 30
DEPLOYMENT_RE = re.compile(r"^[a-z][a-z0-9-]{0,16}$")


def deployment_name(agent_name: str, agent_id: str, override: str | None = None) -> str:
    if override:
        if not DEPLOYMENT_RE.match(override) or override.endswith("-"):
            raise ValueError(f"deployment name {override!r} must match {DEPLOYMENT_RE.pattern}")
        return override
    slug = re.sub(r"[^a-z0-9-]+", "-", (agent_name or "").lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    if not slug or not slug[0].isalpha():
        slug = "a" + slug
    head = slug[:12].rstrip("-")
    h = hashlib.sha1((agent_id or agent_name).encode()).hexdigest()[:4]
    return f"{head}-{h}"


def app_name(deployment: str) -> str:
    name = PREFIX + deployment
    if len(name) > APP_NAME_MAX:
        raise ValueError(f"app name {name!r} exceeds {APP_NAME_MAX} characters")
    return name


def store_names(deployment: str) -> dict[str, str]:
    """Fixed store names (PoC-02: the serverless automatic retry reuses the same stores)."""
    return {"sessions": f"{deployment}-sessions", "memory": f"{deployment}-memory"}
