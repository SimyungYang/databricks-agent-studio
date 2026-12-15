"""ops branch — guardrails per policy tier (Unity Gateway custom Python service policy) · 자율 tier

원본 = Databricks: the UC Python function ``<catalog>.<platform schema>.agent_studio_guard`` attached to each project
model service as the service policy ``agent_studio_guard``; a project's own banned words · topics · refusal text live
in that policy's ``config`` (read back live). This column only holds the tier default the provisioner applies.

guardrails jsonb: {"kr_pii": [rrn|frn|mobile|account|passport…], "prompt_attack": bool, "mode": "ENFORCE"|"LOG"}

Revision ID: ops_0003g
Revises: ops_0002
"""
from alembic import op

revision = "ops_0003g"
down_revision = "ops_0002"
branch_labels = None
depends_on = None

DDL = r"""
ALTER TABLE core.policy_tiers ADD COLUMN IF NOT EXISTS guardrails jsonb NOT NULL DEFAULT '{}'::jsonb;
UPDATE core.policy_tiers SET guardrails = '{"kr_pii": ["rrn", "frn"], "prompt_attack": true, "mode": "ENFORCE"}'::jsonb
 WHERE id = 'std' AND guardrails = '{}'::jsonb;
UPDATE core.policy_tiers
   SET guardrails = '{"kr_pii": ["rrn", "frn", "mobile", "account", "passport"], "prompt_attack": true, "mode": "ENFORCE"}'::jsonb
 WHERE id = 'strict' AND guardrails = '{}'::jsonb;
INSERT INTO core.policy_tiers (id, label, description, allowed_models, guardrails)
SELECT 'open', '자율', '사내 시험 · 개인 실험 — 가드레일은 기록만(차단 없음)', allowed_models,
       '{"prompt_attack": true, "mode": "LOG"}'::jsonb
  FROM core.policy_tiers WHERE id = 'std'
ON CONFLICT (id) DO NOTHING;
INSERT INTO core.beta_features (id, enabled, decided_by, note) VALUES
  ('python_policies', true, 'user-decision-2026-12-10', 'Gateway 맞춤 Python 정책(한국 개인정보 · 금지어 · 프롬프트 공격)')
ON CONFLICT (id) DO NOTHING;
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DELETE FROM core.beta_features WHERE id = 'python_policies'")
    op.execute("DELETE FROM core.policy_tiers WHERE id = 'open'")
    op.execute("ALTER TABLE core.policy_tiers DROP COLUMN IF EXISTS guardrails")
