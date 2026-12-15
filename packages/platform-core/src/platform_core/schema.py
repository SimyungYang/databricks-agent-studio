"""SQLAlchemy Core tables for the 1st slice (plan 5.1 subset). DDL source of truth = Alembic revisions."""

from __future__ import annotations

from sqlalchemy import (BigInteger, Boolean, Column, DateTime, Integer, MetaData, Table, Text, func)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID

metadata = MetaData()

SCHEMAS = ("core", "console", "builder", "skills", "data", "hub")


def _ts(name: str, **kw) -> Column:
    return Column(name, DateTime(timezone=True), server_default=func.now(), **kw)


projects = Table(
    "projects", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("key", Text, nullable=False, unique=True),
    Column("name", Text, nullable=False),
    Column("purpose", Text, nullable=False),
    Column("owner_email", Text, nullable=False),
    Column("data_class", Text, nullable=False),
    Column("external_facing", Boolean, nullable=False, server_default="false"),
    Column("high_impact", Boolean, nullable=False, server_default="false"),
    Column("status", Text, nullable=False, server_default="draft"),
    Column("uc_schema", Text),
    Column("created_by", Text, nullable=False),
    _ts("created_at", nullable=False),
    _ts("updated_at", nullable=False),
    schema="core",
)

approvals = Table(
    "approvals", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("subject_type", Text, nullable=False),
    Column("subject_id", UUID(as_uuid=True), nullable=False),
    Column("step", Integer, nullable=False),
    Column("approver_group", Text, nullable=False),
    Column("decision", Text),
    Column("decided_by", Text),
    Column("decided_at", DateTime(timezone=True)),
    Column("comment", Text),
    Column("due_at", DateTime(timezone=True)),
    schema="core",
)

audit_events = Table(
    "audit_events", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    _ts("at", nullable=False),
    Column("actor", Text, nullable=False),
    Column("action", Text, nullable=False),
    Column("target_type", Text, nullable=False),
    Column("target_id", Text, nullable=False),
    Column("project_id", UUID(as_uuid=True)),
    Column("detail", JSONB, nullable=False, server_default="{}"),
    schema="core",
)

job_runs = Table(
    "job_runs", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("job_kind", Text, nullable=False),
    Column("databricks_job_id", BigInteger, nullable=False),
    Column("run_id", BigInteger),
    Column("subject_type", Text, nullable=False),
    Column("subject_id", UUID(as_uuid=True), nullable=False),
    Column("idempotency_key", Text, nullable=False, unique=True),
    Column("state", Text, nullable=False, server_default="queued"),
    Column("result", JSONB),
    Column("error", Text),
    Column("submitted_by", Text, nullable=False),
    _ts("submitted_at", nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    schema="core",
)

provisioning_runs = Table(
    "provisioning_runs", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("project_id", UUID(as_uuid=True), nullable=False),
    Column("desired_state", JSONB, nullable=False),
    Column("job_run_id", UUID(as_uuid=True)),
    Column("status", Text, nullable=False),
    Column("diff", JSONB),
    Column("error", Text),
    Column("started_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    schema="console",
)

provisioned_resources = Table(
    "provisioned_resources", metadata,
    Column("kind", Text, primary_key=True),
    Column("natural_key", Text, primary_key=True),
    Column("project_id", UUID(as_uuid=True)),
    Column("databricks_id", Text),
    Column("spec_hash", Text, nullable=False),
    Column("state", Text, nullable=False, server_default="present"),
    _ts("updated_at", nullable=False),
    schema="console",
)

agents = Table(
    "agents", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("project_id", UUID(as_uuid=True), nullable=False),
    Column("name", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("description", Text),
    Column("template_id", Text),
    Column("experiment_id", Text),
    Column("hub_status", Text, nullable=False, server_default="private"),
    Column("users_group", Text),
    Column("draft_spec", JSONB),
    Column("draft_updated_at", DateTime(timezone=True)),
    Column("created_by", Text, nullable=False),
    _ts("created_at", nullable=False),
    schema="builder",
)

agent_versions = Table(
    "agent_versions", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("agent_id", UUID(as_uuid=True), nullable=False),
    Column("semver", Text, nullable=False),
    Column("spec", JSONB, nullable=False),
    Column("spec_hash", Text, nullable=False),
    Column("compiled", JSONB),
    Column("quality", JSONB),
    Column("status", Text, nullable=False, server_default="draft"),
    Column("created_by", Text, nullable=False),
    _ts("created_at", nullable=False),
    schema="builder",
)

deployments = Table(
    "deployments", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("agent_version_id", UUID(as_uuid=True), nullable=False),
    Column("target", Text, nullable=False),
    Column("runtime_app", Text, nullable=False),
    Column("endpoint_url", Text),
    Column("environment", Text, nullable=False, server_default="prod"),
    Column("status", Text, nullable=False),
    Column("job_run_id", UUID(as_uuid=True)),
    _ts("created_at", nullable=False),
    schema="builder",
)

placements = Table(
    "placements", metadata,
    Column("runtime_id", Text, primary_key=True),
    Column("agent_id", UUID(as_uuid=True), primary_key=True),
    Column("agent_version_id", UUID(as_uuid=True), nullable=False),
    Column("allowed_groups", ARRAY(Text), nullable=False),
    Column("experiment_id", Text, nullable=False),
    Column("plan_path", Text),
    Column("active", Boolean, nullable=False, server_default="true"),
    _ts("updated_at", nullable=False),
    schema="builder",
)

skills = Table(
    "skills", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("uc_name", Text, nullable=False, unique=True),
    Column("scope", Text, nullable=False),
    Column("project_id", UUID(as_uuid=True)),
    Column("owner_group", Text, nullable=False),
    Column("risk", Text, nullable=False),
    Column("requires_tools", ARRAY(Text), nullable=False, server_default="{}"),
    Column("description", Text),
    Column("certified_version", Text),
    Column("status", Text, nullable=False, server_default="draft"),
    schema="skills",
)

chat_turns = Table(
    "chat_turns", metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("agent_id", UUID(as_uuid=True), nullable=False),
    Column("agent_version_id", UUID(as_uuid=True)),
    Column("session_id", Text, nullable=False),
    Column("invocation_id", Text),
    Column("trace_id", Text),
    Column("user_email", Text, nullable=False),
    Column("question_preview", Text),
    Column("answer_preview", Text),
    Column("status", Text, nullable=False),
    Column("feedback_value", Boolean),
    Column("feedback_comment", Text),
    Column("feedback_logged", Boolean, nullable=False, server_default="false"),
    Column("latency_ms", Integer),
    Column("interrupt", JSONB),
    Column("decided_at", DateTime(timezone=True)),
    _ts("created_at", nullable=False),
    schema="hub",
)

policy_tiers = Table(
    "policy_tiers", metadata,
    Column("id", Text, primary_key=True),
    Column("label", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=""),
    Column("allowed_models", ARRAY(Text), nullable=False, server_default="{}"),
    # enforced by Databricks (Unity Gateway service policy · rate limits — provisioner/governance.py). The old
    # redact_traces · domestic_only · max_tokens_cap columns stay in the DB (server defaults) — 사용 안 함, 정리 단계에서
    # 삭제 검토 (ops_0003 은 versions_pending 에 보류, 리드 결정 2026-12-11).
    Column("pii_action", Text),
    Column("pii_classifiers", ARRAY(Text), nullable=False, server_default="{}"),
    Column("user_tokens_per_min", Integer),
    Column("updated_by", Text, nullable=False, server_default="system"),
    _ts("updated_at", nullable=False),
    schema="core",
)
