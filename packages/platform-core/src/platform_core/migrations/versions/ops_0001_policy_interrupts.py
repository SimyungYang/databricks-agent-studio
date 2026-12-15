"""ops branch — policy tiers + stored HITL interrupts on chat turns

Revision ID: ops_0001
Revises: 0001_slice
"""
from alembic import op

revision = "ops_0001"
down_revision = "0001_slice"
branch_labels = ("ops",)

DDL = r"""
ALTER TABLE hub.chat_turns ADD COLUMN IF NOT EXISTS interrupt jsonb;
ALTER TABLE hub.chat_turns ADD COLUMN IF NOT EXISTS decided_at timestamptz;

CREATE TABLE IF NOT EXISTS core.policy_tiers (
  id text PRIMARY KEY,
  label text NOT NULL,
  description text NOT NULL DEFAULT '',
  allowed_models text[] NOT NULL DEFAULT '{}',
  redact_traces boolean NOT NULL DEFAULT false,
  domestic_only boolean NOT NULL DEFAULT false,
  max_tokens_cap int,
  updated_by text NOT NULL DEFAULT 'system',
  updated_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO core.policy_tiers (id, label, description, allowed_models, redact_traces, domestic_only, max_tokens_cap)
VALUES ('std', '표준', '사내 업무용 기본 등급',
        ARRAY['system.ai.claude-sonnet-5-5','system.ai.claude-haiku-5-5','system.ai.gpt-5-5','system.ai.claude-opus-5-5'],
        false, false, 8192),
       ('strict', '엄격', '대외 서비스 · 민감 데이터 — 트레이스 가리기, 작은 출력',
        ARRAY['system.ai.claude-sonnet-5-5'], true, false, 4096)
ON CONFLICT (id) DO NOTHING;
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS core.policy_tiers")
    op.execute("ALTER TABLE hub.chat_turns DROP COLUMN IF EXISTS interrupt")
    op.execute("ALTER TABLE hub.chat_turns DROP COLUMN IF EXISTS decided_at")
