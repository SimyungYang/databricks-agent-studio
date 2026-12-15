"""ops branch — Beta approval row for UC agent services (external A2A registration · permissions)

원본 = UC agent services (Beta). This row only records the admin approval (user decision 2026-12-10).

Revision ID: ops_0005
Revises: ops_0003g
"""
from alembic import op

revision = "ops_0005"
down_revision = "ops_0003g"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO core.beta_features (id, enabled, decided_by, note) VALUES "
               "('agent_services', true, 'user-decision-2026-12-10', 'UC agent services(외부 A2A 에이전트 등록 · 권한)') "
               "ON CONFLICT (id) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM core.beta_features WHERE id = 'agent_services'")
