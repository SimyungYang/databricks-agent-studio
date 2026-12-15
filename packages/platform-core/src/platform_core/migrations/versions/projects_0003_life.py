"""projects branch — 과제 보관 · 삭제 상태 (T190B2). 열 하나를 더하기만 한다 (멱등).

``life`` = {"state": "archived" | "deleted", "by", "at", "why", "prev"} — 앱의 과제 목록 상태만이다.
보관 · 삭제해도 Databricks 자원(그룹 · 스키마 · 모델 서비스 · 태그 · 폴더)은 지우지 않는다.
비어 있으면(``{}``) 보통 과제. core.projects.status CHECK 은 건드리지 않으려고 별도 열로 둔다.

Revision ID: projects_0003
Revises: projects_0002
"""
from alembic import op

revision = "projects_0003"
down_revision = "projects_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE core.project_attrs ADD COLUMN IF NOT EXISTS life jsonb NOT NULL DEFAULT '{}'")


def downgrade() -> None:
    pass
