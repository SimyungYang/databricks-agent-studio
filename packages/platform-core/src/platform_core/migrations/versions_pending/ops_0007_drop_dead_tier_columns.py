"""ops branch — drop the tier settings nothing enforced (redact_traces · domestic_only · max_tokens_cap)

원본 = Unity Gateway (ops_0002): PII → UC service policy, token cap → model service rate limit. Ships together with
``platform_core.schema.policy_tiers`` listing pii_action · pii_classifiers · user_tokens_per_min instead.

Revision ID: ops_0007
Revises: ops_0006
"""
from alembic import op

revision = "ops_0007"
down_revision = "ops_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for c in ("redact_traces", "domestic_only", "max_tokens_cap"):
        op.execute(f"ALTER TABLE core.policy_tiers DROP COLUMN IF EXISTS {c}")


def downgrade() -> None:
    op.execute("ALTER TABLE core.policy_tiers ADD COLUMN IF NOT EXISTS redact_traces boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE core.policy_tiers ADD COLUMN IF NOT EXISTS domestic_only boolean NOT NULL DEFAULT false")
    op.execute("ALTER TABLE core.policy_tiers ADD COLUMN IF NOT EXISTS max_tokens_cap int")
    op.execute("UPDATE core.policy_tiers SET redact_traces = (pii_action IS NOT NULL)")
