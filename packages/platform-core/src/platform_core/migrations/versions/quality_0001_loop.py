"""quality branch — quality loop state (issue inbox · datasets · scorers · evaluation runs · gate · scans)

Originals live in MLflow on Databricks (traces · assessments · evaluation datasets · registered scorers ·
evaluation runs). These tables keep only what the shell needs to show the 7-step flow: inbox item status,
the scorer configs a project chose, evaluation run history with a compact per-row result, gate verdicts.

Revision ID: quality_0001
Revises: 0001_slice
"""
from alembic import op

revision = "quality_0001"
down_revision = "0001_slice"
branch_labels = ("quality",)

DDL = r"""
CREATE SCHEMA IF NOT EXISTS quality;

CREATE TABLE IF NOT EXISTS quality.issues (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL REFERENCES builder.agents(id),
  trace_id text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('error','slow','tokens','dislike','scorer_fail')),
  score double precision,
  detail jsonb NOT NULL DEFAULT '{}',
  cause_label text,
  cause_rationale text,
  status text NOT NULL DEFAULT 'open'
    CHECK (status IN ('open','labeled','in_dataset','fixing','fixed','dismissed')),
  trace_time timestamptz,
  first_seen timestamptz NOT NULL DEFAULT now(),
  last_seen timestamptz NOT NULL DEFAULT now(),
  updated_by text,
  UNIQUE (agent_id, trace_id, kind)
);
CREATE INDEX IF NOT EXISTS issues_agent ON quality.issues (agent_id, status, trace_time DESC);

CREATE TABLE IF NOT EXISTS quality.scans (
  id uuid PRIMARY KEY,
  agent_id uuid REFERENCES builder.agents(id),     -- null = scheduled scan over all agents
  job_run_id uuid,
  databricks_run_id bigint UNIQUE,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','applied','failed')),
  summary jsonb,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  applied_at timestamptz
);

CREATE TABLE IF NOT EXISTS quality.datasets (
  agent_id uuid PRIMARY KEY REFERENCES builder.agents(id),
  uc_name text UNIQUE NOT NULL,
  dataset_id text,
  row_count int NOT NULL DEFAULT 0,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS quality.scorers (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL REFERENCES builder.agents(id),
  name text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('builtin','guidelines','judge','code')),
  config jsonb NOT NULL,
  required boolean NOT NULL DEFAULT true,
  threshold double precision NOT NULL DEFAULT 0.8,
  monitor_state text NOT NULL DEFAULT 'off'
    CHECK (monitor_state IN ('off','pending','active','stopped','failed')),
  sample_rate double precision,
  filter_string text,
  monitor_result jsonb,
  monitor_job_run_id uuid,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (agent_id, name)
);

CREATE TABLE IF NOT EXISTS quality.eval_runs (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL REFERENCES builder.agents(id),
  agent_version_id uuid,
  version_label text NOT NULL,
  dataset_uc_name text,
  scorer_names text[] NOT NULL DEFAULT '{}',
  scorers jsonb NOT NULL DEFAULT '[]',
  job_run_id uuid,
  mlflow_run_id text,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed')),
  metrics jsonb,
  rows jsonb,
  gate jsonb,
  error text,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS eval_runs_agent ON quality.eval_runs (agent_id, created_at DESC);

CREATE TABLE IF NOT EXISTS quality.agent_settings (
  agent_id uuid PRIMARY KEY REFERENCES builder.agents(id),
  gate jsonb NOT NULL DEFAULT '{}',
  scan jsonb NOT NULL DEFAULT '{}',
  updated_by text,
  updated_at timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    for t in ("agent_settings", "eval_runs", "scorers", "datasets", "scans", "issues"):
        op.execute(f"DROP TABLE IF EXISTS quality.{t}")
