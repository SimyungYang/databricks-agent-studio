"""connectors branch — 외부 원천 연결 요청 (UI v2 데이터 · 지식 › 외부 원천 갤러리, ui-plan-v2 5.12.1)

requests: a builder asks for a source that is not in the gallery yet (or asks an admin to open a gated one).
Platform admins decide in 관리 · 작업함. The connected sources themselves are data.connections rows (kind 'external')
whose config keeps the connector id, the connection method and the Databricks object names.

native 없음: Databricks 에는 "아직 없는 원천을 관리자에게 요청" 하는 객체가 없어 요청 · 결정만 앱에 둔다 (원천 데이터 · 자격 증명은 UC 연결에).

Revision ID: connectors_0001
Revises: 0001_slice
"""
from alembic import op

revision = "connectors_0001"
down_revision = "0001_slice"
branch_labels = ("connectors",)
depends_on = None

DDL = r"""
CREATE SCHEMA IF NOT EXISTS connectors;

CREATE TABLE IF NOT EXISTS connectors.requests (
  id uuid PRIMARY KEY,
  connector_id text,
  source_name text NOT NULL,
  category text,
  purpose text NOT NULL DEFAULT '',
  project_id uuid,
  requested_by text NOT NULL,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','done')),
  decided_by text, decided_at timestamptz, comment text,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS connector_requests_status ON connectors.requests (status, created_at DESC);
CREATE INDEX IF NOT EXISTS connector_requests_by ON connectors.requests (requested_by, created_at DESC);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS connectors.requests; DROP SCHEMA IF EXISTS connectors;")
