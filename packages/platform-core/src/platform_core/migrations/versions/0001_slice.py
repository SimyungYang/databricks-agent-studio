"""1st slice tables — core · console · builder · skills · hub (plan 5.1 subset)

Revision ID: 0001_slice
Revises:
"""
from alembic import op

revision = "0001_slice"
down_revision = None

DDL = r"""
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS console;
CREATE SCHEMA IF NOT EXISTS builder;
CREATE SCHEMA IF NOT EXISTS skills;
CREATE SCHEMA IF NOT EXISTS data;
CREATE SCHEMA IF NOT EXISTS hub;

CREATE TABLE core.projects (
  id uuid PRIMARY KEY,
  key text UNIQUE NOT NULL CHECK (key ~ '^[a-z][a-z0-9-]{1,30}[a-z0-9]$'),
  name text NOT NULL,
  purpose text NOT NULL,
  owner_email text NOT NULL,
  data_class text NOT NULL CHECK (data_class IN ('public','internal','confidential','restricted')),
  external_facing boolean NOT NULL DEFAULT false,
  high_impact boolean NOT NULL DEFAULT false,
  status text NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft','pending_approval','approved','provisioning','active','failed','rejected','closed')),
  uc_schema text,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE core.approvals (
  id uuid PRIMARY KEY,
  subject_type text NOT NULL
    CHECK (subject_type IN ('project','access','skill_cert','publish','promotion','tool_call')),
  subject_id uuid NOT NULL,
  step int NOT NULL,
  approver_group text NOT NULL,
  decision text CHECK (decision IN ('approved','rejected','returned')),
  decided_by text, decided_at timestamptz, comment text,
  due_at timestamptz,
  UNIQUE (subject_type, subject_id, step)
);

CREATE TABLE core.audit_events (
  id uuid PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  action text NOT NULL,
  target_type text NOT NULL, target_id text NOT NULL,
  project_id uuid,
  detail jsonb NOT NULL DEFAULT '{}'
);
ALTER TABLE core.audit_events REPLICA IDENTITY FULL;
CREATE INDEX audit_events_at ON core.audit_events (at DESC);

CREATE TABLE core.job_runs (
  id uuid PRIMARY KEY,
  job_kind text NOT NULL,
  databricks_job_id bigint NOT NULL, run_id bigint,
  subject_type text NOT NULL, subject_id uuid NOT NULL,
  idempotency_key text UNIQUE NOT NULL,
  state text NOT NULL DEFAULT 'queued',
  result jsonb, error text,
  submitted_by text NOT NULL, submitted_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
);
CREATE INDEX job_runs_subject ON core.job_runs (subject_type, subject_id);

CREATE TABLE console.provisioning_runs (
  id uuid PRIMARY KEY, project_id uuid NOT NULL REFERENCES core.projects(id),
  desired_state jsonb NOT NULL,
  job_run_id uuid REFERENCES core.job_runs(id),
  status text NOT NULL, diff jsonb, error text,
  started_at timestamptz, finished_at timestamptz
);

CREATE TABLE console.provisioned_resources (
  kind text NOT NULL,
  natural_key text NOT NULL,
  project_id uuid REFERENCES core.projects(id),
  databricks_id text,
  spec_hash text NOT NULL,
  state text NOT NULL DEFAULT 'present' CHECK (state IN ('present','drifted','deleted')),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, natural_key)
);

CREATE TABLE builder.agents (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL REFERENCES core.projects(id),
  name text NOT NULL, display_name text NOT NULL, description text,
  template_id text,
  experiment_id text,
  hub_status text NOT NULL DEFAULT 'private' CHECK (hub_status IN ('private','listed','certified','retired')),
  users_group text,
  draft_spec jsonb,
  draft_updated_at timestamptz,
  created_by text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, name)
);

CREATE TABLE builder.agent_versions (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL REFERENCES builder.agents(id),
  semver text NOT NULL,
  spec jsonb NOT NULL,
  spec_hash text NOT NULL,
  compiled jsonb,
  quality jsonb,
  status text NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft','validated','gated','publishing','published','superseded','failed')),
  created_by text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (agent_id, semver)
);

CREATE TABLE builder.deployments (
  id uuid PRIMARY KEY,
  agent_version_id uuid NOT NULL REFERENCES builder.agent_versions(id),
  target text NOT NULL CHECK (target IN ('shared','dedicated','genie','job')),
  runtime_app text NOT NULL,
  endpoint_url text,
  environment text NOT NULL DEFAULT 'prod' CHECK (environment IN ('play','prod')),
  status text NOT NULL, job_run_id uuid REFERENCES core.job_runs(id),
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE builder.placements (
  runtime_id text NOT NULL,
  agent_id uuid NOT NULL REFERENCES builder.agents(id),
  agent_version_id uuid NOT NULL REFERENCES builder.agent_versions(id),
  allowed_groups text[] NOT NULL,
  experiment_id text NOT NULL,
  plan_path text,
  active boolean NOT NULL DEFAULT true,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (runtime_id, agent_id)
);

CREATE TABLE skills.skills (
  id uuid PRIMARY KEY,
  uc_name text UNIQUE NOT NULL,
  scope text NOT NULL CHECK (scope IN ('standard','project')),
  project_id uuid REFERENCES core.projects(id),
  owner_group text NOT NULL, risk text NOT NULL CHECK (risk IN ('read','write','external')),
  requires_tools text[] NOT NULL DEFAULT '{}',
  description text,
  certified_version text, status text NOT NULL DEFAULT 'draft'
);

CREATE TABLE hub.chat_turns (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL REFERENCES builder.agents(id),
  agent_version_id uuid,
  session_id text NOT NULL,
  invocation_id text,
  trace_id text,
  user_email text NOT NULL,
  question_preview text,
  answer_preview text,
  status text NOT NULL,
  feedback_value boolean,
  feedback_comment text,
  feedback_logged boolean NOT NULL DEFAULT false,
  latency_ms int,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX chat_turns_agent ON hub.chat_turns (agent_id, created_at DESC);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    for s in ("hub.chat_turns", "skills.skills", "builder.placements", "builder.deployments",
              "builder.agent_versions", "builder.agents", "console.provisioned_resources",
              "console.provisioning_runs", "core.job_runs", "core.audit_events", "core.approvals",
              "core.projects"):
        op.execute(f"DROP TABLE IF EXISTS {s}")
