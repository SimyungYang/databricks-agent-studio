"""ops branch — Beta approval row for prompt optimization (MLflow optimize_prompts · GEPA)

원본 = MLflow optimize_prompts → Prompt Registry versions. This row only records the admin approval
(Databricks has no "this platform approved a Beta" record — native 없음).

Revision ID: ops_0006
Revises: ops_0005
"""
from alembic import op

revision = "ops_0006"
down_revision = "ops_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("INSERT INTO core.beta_features (id, enabled, decided_by, note) VALUES "
               "('prompt_optimization', true, 'user-decision-2026-12-10', '지침 자동 개선(MLflow optimize_prompts · GEPA)') "
               "ON CONFLICT (id) DO NOTHING")


def downgrade() -> None:
    op.execute("DELETE FROM core.beta_features WHERE id = 'prompt_optimization'")
