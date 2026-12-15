"""Data connections · memory — state and history only (the data itself lives in Databricks).

Tables (schema ``data``, created by 0001_slice):
- connections      — connection blocks (structured · documents · terms · metric view · external) and their chosen settings
- ingest_runs      — build / ingest runs of a block (Genie build Job · document ingest Job) and their step status
- search_configs   — saved search-option combinations of a document block (one may be chosen)
- search_evals     — option-combination comparisons (recall@k per combination, measured by a Job)
- memory_rules     — which memory · session store serves a project or a data class, retention days
- memory_deletions — "delete my memory" and retention purge requests (memory_purge Job)

Revision ID: data_0001_connect
Revises: 0001_slice
"""
from alembic import op

revision = "data_0001_connect"
down_revision = "0001_slice"
branch_labels = ("data",)
depends_on = None

DDL = r"""
CREATE SCHEMA IF NOT EXISTS data;

CREATE TABLE IF NOT EXISTS data.connections (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN ('genie','search','terms','metric_view','external')),
  name text NOT NULL CHECK (name ~ '^[a-z][a-z0-9_]{1,46}[a-z0-9]$'),
  display_name text NOT NULL,
  description text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft','building','indexing','ready','failed','archived')),
  resource_ref text,
  config jsonb NOT NULL DEFAULT '{}',
  retrieval jsonb,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (project_id, name)
);
CREATE INDEX IF NOT EXISTS connections_project ON data.connections (project_id, kind);

CREATE TABLE IF NOT EXISTS data.ingest_runs (
  id uuid PRIMARY KEY,
  connection_id uuid NOT NULL REFERENCES data.connections(id) ON DELETE CASCADE,
  job_run_id uuid,
  kind text NOT NULL CHECK (kind IN ('genie_build','rag_ingest','rag_refresh')),
  status text NOT NULL DEFAULT 'queued'
    CHECK (status IN ('queued','running','succeeded','failed')),
  steps jsonb NOT NULL DEFAULT '[]',
  result jsonb,
  applied boolean NOT NULL DEFAULT false,
  requested_by text NOT NULL,
  started_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS ingest_runs_conn ON data.ingest_runs (connection_id, started_at DESC);

CREATE TABLE IF NOT EXISTS data.search_configs (
  id uuid PRIMARY KEY,
  connection_id uuid NOT NULL REFERENCES data.connections(id) ON DELETE CASCADE,
  label text NOT NULL,
  retrieval jsonb NOT NULL,
  chosen boolean NOT NULL DEFAULT false,
  source_eval_id uuid,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS data.search_evals (
  id uuid PRIMARY KEY,
  connection_id uuid NOT NULL REFERENCES data.connections(id) ON DELETE CASCADE,
  job_run_id uuid,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed')),
  k int NOT NULL DEFAULT 5,
  combos jsonb NOT NULL,
  results jsonb,
  applied boolean NOT NULL DEFAULT false,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS search_evals_conn ON data.search_evals (connection_id, created_at DESC);

CREATE TABLE IF NOT EXISTS data.memory_rules (
  id uuid PRIMARY KEY,
  scope_type text NOT NULL CHECK (scope_type IN ('project','data_class')),
  scope_key text NOT NULL,
  memory_store text,
  session_store text,
  retention_days int NOT NULL DEFAULT 90 CHECK (retention_days BETWEEN 1 AND 730),
  actor_mode text NOT NULL DEFAULT 'per_user' CHECK (actor_mode IN ('per_user','per_team')),
  updated_by text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (scope_type, scope_key)
);

CREATE TABLE IF NOT EXISTS data.memory_deletions (
  id uuid PRIMARY KEY,
  actor_email text,
  mode text NOT NULL CHECK (mode IN ('user','retention')),
  scope jsonb NOT NULL DEFAULT '{}',
  job_run_id uuid,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed')),
  result jsonb,
  requested_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS memory_deletions_actor ON data.memory_deletions (actor_email, created_at DESC);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("""DROP TABLE IF EXISTS data.memory_deletions; DROP TABLE IF EXISTS data.memory_rules;
                  DROP TABLE IF EXISTS data.search_evals; DROP TABLE IF EXISTS data.search_configs;
                  DROP TABLE IF EXISTS data.ingest_runs; DROP TABLE IF EXISTS data.connections;""")
