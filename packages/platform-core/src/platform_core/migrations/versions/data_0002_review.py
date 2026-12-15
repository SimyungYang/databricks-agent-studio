"""Data · 지식 검토 탭 — UC 표 · 열 설명(COMMENT) 초안 대기열.

The description itself is saved in Unity Catalog (``COMMENT ON TABLE`` · ``ALTER TABLE … ALTER COLUMN … COMMENT``,
run with the saving person's identity). This table keeps only the review state of a draft: who proposed it, the text
before / after, and who saved · returned it. No copy of the catalog.

Revision ID: data_0002_review
Revises: data_0001_connect
"""
from alembic import op

revision = "data_0002_review"
down_revision = "data_0001_connect"
branch_labels = None
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS data.comment_drafts (
  id uuid PRIMARY KEY,
  project_id uuid NOT NULL,
  table_fq text NOT NULL,
  column_name text,
  before_text text,
  draft_text text NOT NULL,
  source text NOT NULL DEFAULT 'model' CHECK (source IN ('model','person','issue')),
  sensitive jsonb NOT NULL DEFAULT '[]',
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','saved','returned','canceled')),
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  decided_by text,
  decided_at timestamptz,
  memo text
);
CREATE INDEX IF NOT EXISTS comment_drafts_project_status ON data.comment_drafts (project_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS comment_drafts_one_pending
  ON data.comment_drafts (table_fq, coalesce(column_name, '')) WHERE status = 'pending';
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS data.comment_drafts")
