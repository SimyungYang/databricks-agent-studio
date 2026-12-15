"""Platform settings — every environment-specific name lives here (catalog can be changed later)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(name: str, default: str = "") -> str:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    catalog: str = field(default_factory=lambda: _env("AS_CATALOG", "agent_studio"))
    platform_schema: str = field(default_factory=lambda: _env("AS_PLATFORM_SCHEMA", "agent_platform"))
    project_schema_prefix: str = field(default_factory=lambda: _env("AS_PROJECT_SCHEMA_PREFIX", "agt_"))
    warehouse_id: str = field(default_factory=lambda: _env("AS_WAREHOUSE_ID", "0123456789abcdef"))
    default_model: str = field(default_factory=lambda: _env("AS_DEFAULT_MODEL", "system.ai.claude-sonnet-5-5"))
    admin_group: str = field(default_factory=lambda: _env("AS_ADMIN_GROUP", "admins"))
    # Lakebase
    lakebase_endpoint: str = field(default_factory=lambda: _env(
        "LAKEBASE_ENDPOINT", "projects/agent-studio/branches/production/endpoints/primary"))
    token_refresh_s: int = field(default_factory=lambda: int(_env("AS_TOKEN_REFRESH_S", "1800")))
    # Jobs (injected from app resources via valueFrom)
    provisioner_job_id: str = field(default_factory=lambda: _env("AS_PROVISIONER_JOB_ID"))
    publish_job_id: str = field(default_factory=lambda: _env("AS_PUBLISH_JOB_ID"))
    # Shared harness runtime
    runtime_app: str = field(default_factory=lambda: _env("AS_RUNTIME_APP", "agent-bricks-agent-studio-rt"))
    runtime_id: str = field(default_factory=lambda: _env("AS_RUNTIME_ID", "rt-std-a"))
    runtime_url: str = field(default_factory=lambda: _env("AS_RUNTIME_URL"))
    runtime_mode: str = field(default_factory=lambda: _env("AS_RUNTIME_MODE", "remote"))  # remote | inprocess

    @property
    def platform_schema_full(self) -> str:
        return f"{self.catalog}.{self.platform_schema}"

    @property
    def placements_volume(self) -> str:
        return f"/Volumes/{self.catalog}/{self.platform_schema}/placements"

    @property
    def skills_volume(self) -> str:
        return f"/Volumes/{self.catalog}/{self.platform_schema}/skills"

    def project_schema(self, key: str) -> str:
        return f"{self.project_schema_prefix}{key.replace('-', '_')}"


def get_settings() -> Settings:
    return Settings()
