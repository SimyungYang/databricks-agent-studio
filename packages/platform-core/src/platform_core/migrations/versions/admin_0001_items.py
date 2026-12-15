"""admin branch — 관리 콘솔 설정 항목 (공지 · 승인 규칙 · 기본값) + 버전 기록 (T190H)

native 없음: Databricks 에 "앱 공지" · "업무 승인 규칙" · "새 과제 기본값" 객체가 없다.
값은 앱 설정이고, 실제 강제는 각 기능(하네스 사람 승인 · 계정 예산 · 프로비저너)이 한다.
초안(draft) · 게시본(published)을 나누고, 게시마다 버전 행을 남긴다. 바꾼 사람 · 시각은 core.audit_events 에도 남는다.

Revision ID: admin_0001
Revises: 0001_slice
"""
from alembic import op

revision = "admin_0001"
down_revision = "0001_slice"
branch_labels = ("admin",)
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS core.admin_items (
  kind text NOT NULL CHECK (kind IN ('notice','approval_rule','defaults')),
  id text NOT NULL,
  name text NOT NULL,
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
  draft jsonb,
  published jsonb,
  version int NOT NULL DEFAULT 0,
  created_by text NOT NULL, updated_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, id)
);
CREATE TABLE IF NOT EXISTS core.admin_item_versions (
  kind text NOT NULL,
  id text NOT NULL,
  version int NOT NULL,
  body jsonb NOT NULL,
  memo text NOT NULL DEFAULT '',
  published_by text NOT NULL,
  published_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (kind, id, version)
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS core.admin_item_versions; DROP TABLE IF EXISTS core.admin_items;")
