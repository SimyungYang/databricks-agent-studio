"""quality branch — issue kind 'guardrail' (a Unity Gateway service policy denied the call)

원본 = the trace (tag ``agent_studio.guardrail``) and the Gateway policy decision; the inbox row is flow state only.

Revision ID: quality_0002g
Revises: quality_0001
"""
from alembic import op

revision = "quality_0002g"
down_revision = "quality_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE quality.issues DROP CONSTRAINT IF EXISTS issues_kind_check")
    op.execute("ALTER TABLE quality.issues ADD CONSTRAINT issues_kind_check "
               "CHECK (kind IN ('error','slow','tokens','dislike','scorer_fail','guardrail'))")


def downgrade() -> None:
    op.execute("DELETE FROM quality.issues WHERE kind = 'guardrail'")
    op.execute("ALTER TABLE quality.issues DROP CONSTRAINT IF EXISTS issues_kind_check")
    op.execute("ALTER TABLE quality.issues ADD CONSTRAINT issues_kind_check "
               "CHECK (kind IN ('error','slow','tokens','dislike','scorer_fail'))")
