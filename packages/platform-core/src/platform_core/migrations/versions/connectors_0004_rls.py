"""connectors branch — 자격 증명 풀 행 보안(RLS): 에이전트 앱 SP 는 자기 과제의 풀만 봄 (리드 결정 2026-12-11).

pool_principals: Postgres role of an agent app SP ↔ project it serves (the publish flow inserts the row when it gives
the app its minimal grants). RLS policies on pools · pool_accounts · pool_usage let a role see only its projects' rows.
The shell (table owner) is not affected: owners bypass RLS (no FORCE). The feed (CDF) still sees every change.

native 없음: Lakebase 는 Postgres 이므로 행 보안은 Postgres RLS 그대로 — 매핑 표만 앱이 둠.

Revision ID: connectors_0004
Revises: connectors_0003
"""
from alembic import op

revision = "connectors_0004"
down_revision = "connectors_0003"
branch_labels = None
depends_on = None

MINE = "project_id IN (SELECT pp.project_id FROM connectors.pool_principals pp WHERE pp.principal = current_user)"
DDL = f"""
CREATE TABLE IF NOT EXISTS connectors.pool_principals (
  principal text NOT NULL,
  project_id uuid NOT NULL,
  added_by text NOT NULL,
  added_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (principal, project_id)
);
ALTER TABLE connectors.pool_principals REPLICA IDENTITY FULL;

ALTER TABLE connectors.pools ENABLE ROW LEVEL SECURITY;
ALTER TABLE connectors.pool_accounts ENABLE ROW LEVEL SECURITY;
ALTER TABLE connectors.pool_usage ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS pools_by_project ON connectors.pools;
CREATE POLICY pools_by_project ON connectors.pools USING ({MINE});
DROP POLICY IF EXISTS pool_accounts_by_project ON connectors.pool_accounts;
CREATE POLICY pool_accounts_by_project ON connectors.pool_accounts
  USING (pool_id IN (SELECT p.id FROM connectors.pools p WHERE p.{MINE}));
DROP POLICY IF EXISTS pool_usage_by_project ON connectors.pool_usage;
CREATE POLICY pool_usage_by_project ON connectors.pool_usage
  USING (pool_id IN (SELECT p.id FROM connectors.pools p WHERE p.{MINE}))
  WITH CHECK (pool_id IN (SELECT p.id FROM connectors.pools p WHERE p.{MINE}));
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("""DROP POLICY IF EXISTS pool_usage_by_project ON connectors.pool_usage;
                  DROP POLICY IF EXISTS pool_accounts_by_project ON connectors.pool_accounts;
                  DROP POLICY IF EXISTS pools_by_project ON connectors.pools;
                  ALTER TABLE connectors.pool_usage DISABLE ROW LEVEL SECURITY;
                  ALTER TABLE connectors.pool_accounts DISABLE ROW LEVEL SECURITY;
                  ALTER TABLE connectors.pools DISABLE ROW LEVEL SECURITY;
                  DROP TABLE IF EXISTS connectors.pool_principals;""")
