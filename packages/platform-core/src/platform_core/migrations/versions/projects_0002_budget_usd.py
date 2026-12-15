"""projects branch — 신청 예산을 목록가 USD 로 (트랙 H 예산 계약). projects_0001 첫 모양(budget_krw)이 이미 적용된
브랜치도 같은 모양이 되게 열을 더하기만 한다 (옛 열은 두고 쓰지 않음).

Revision ID: projects_0002
Revises: projects_0001
"""
from alembic import op

revision = "projects_0002"
down_revision = "projects_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE core.project_attrs ADD COLUMN IF NOT EXISTS budget_usd numeric(14,2)")


def downgrade() -> None:
    pass
