"""connectors branch — 자격 증명 풀 (연결 › 자격 증명, 사용자 필수 요구 2026-12-11 · 리드 조건)

pools: one source (e.g. a public lookup API) with several of the project's own accounts. ``mode`` stays 'single' until
a platform admin approves pooling with an explicit terms-of-service confirmation (who · when · terms link).
pool_accounts: member UC connections (the secrets live in UC, not here) with that account's own limits and pause state.
pool_usage: one row per call — which account, who, result — the per-account counters, the audit trail and the cache
key. Kept in Lakebase because the pick needs per-request transactional counters; reports read it directly.

native 없음: Databricks has no "several accounts of one source with per-account limits" object; UC connections hold
the credentials, the shell keeps only membership · limits · counters. No IP / proxy / fingerprint / captcha features.

Revision ID: connectors_0002
Revises: connectors_0001
"""
from alembic import op

revision = "connectors_0002"
down_revision = "connectors_0001"
branch_labels = None
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS connectors.pools (
  id uuid PRIMARY KEY,
  name text NOT NULL,
  source text NOT NULL,
  project_id uuid,
  mode text NOT NULL DEFAULT 'single' CHECK (mode IN ('single','pool')),
  strategy text NOT NULL DEFAULT 'round_robin' CHECK (strategy IN ('round_robin','most_remaining')),
  cache_days int NOT NULL DEFAULT 0,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','pending_approval','archived')),
  tos_url text,
  tos_confirmed boolean NOT NULL DEFAULT false,
  approved_by text, approved_at timestamptz,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS connectors.pool_accounts (
  pool_id uuid NOT NULL REFERENCES connectors.pools(id) ON DELETE CASCADE,
  connection_name text NOT NULL,
  owner text NOT NULL,
  per_minute int,
  per_day int,
  position int NOT NULL DEFAULT 0,
  paused boolean NOT NULL DEFAULT false,
  paused_reason text, paused_at timestamptz,
  PRIMARY KEY (pool_id, connection_name)
);

CREATE TABLE IF NOT EXISTS connectors.pool_usage (
  id uuid PRIMARY KEY,
  pool_id uuid NOT NULL REFERENCES connectors.pools(id) ON DELETE CASCADE,
  connection_name text NOT NULL,
  caller text NOT NULL,
  cache_key text,
  status text NOT NULL DEFAULT 'picked',
  at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS pool_usage_window ON connectors.pool_usage (pool_id, connection_name, at DESC);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS connectors.pool_usage; DROP TABLE IF EXISTS connectors.pool_accounts; "
               "DROP TABLE IF EXISTS connectors.pools;")
