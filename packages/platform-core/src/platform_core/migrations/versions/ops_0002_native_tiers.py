"""ops branch — policy tiers enforced by Unity Gateway · Beta feature approvals

원본 = Databricks:
- 허용 모델 → 과제 모델 서비스 경로 + EXECUTE (Unity Gateway, GA)
- 개인정보 가리기 · 차단 → UC 서비스 정책 Sensitive Data Detection (Beta "Unity Gateway Service Policies")
- 사용자별 토큰 한도 → 모델 서비스 rate_limits RATE_LIMIT_KEY_USER_DEFAULT (GA)
- 과제의 등급 → 과제 스키마 UC 태그 ``agent_studio_tier`` (이 표에 과제 ↔ 등급 연결 없음)
Retired (never enforced anywhere): redact_traces · domestic_only · max_tokens_cap. Rows that had
redact_traces = true get the PII mask guardrail instead. The API · screens stop using them now; the columns are
dropped by ops_0003 together with the shared ``platform_core.schema.policy_tiers`` change (so a deploy that still
selects them never breaks).

core.beta_features — native 없음: Databricks has workspace Previews but no per-app "admin approved this Beta for
Agent Studio" record; only the decision (who · when) is kept. The Beta itself is the Databricks feature.

Revision ID: ops_0002
Revises: ops_0001
"""
from alembic import op

revision = "ops_0002"
down_revision = "ops_0001"
branch_labels = None
depends_on = None

DDL = r"""
ALTER TABLE core.policy_tiers ADD COLUMN IF NOT EXISTS pii_action text;
ALTER TABLE core.policy_tiers ADD COLUMN IF NOT EXISTS pii_classifiers text[] NOT NULL DEFAULT '{}';
ALTER TABLE core.policy_tiers ADD COLUMN IF NOT EXISTS user_tokens_per_min int;
UPDATE core.policy_tiers
   SET pii_action = 'MASK', pii_classifiers = ARRAY['email_address','phone_number','credit_card']
 WHERE redact_traces AND pii_action IS NULL;
UPDATE core.policy_tiers SET user_tokens_per_min = 20000,
       description = '대외 서비스 · 민감 데이터 — 개인정보 가리기(Gateway 서비스 정책) · 사용자별 토큰 한도'
 WHERE id = 'strict' AND user_tokens_per_min IS NULL;

CREATE TABLE IF NOT EXISTS core.beta_features (
  id text PRIMARY KEY,
  enabled boolean NOT NULL DEFAULT false,
  decided_by text NOT NULL DEFAULT 'system',
  decided_at timestamptz NOT NULL DEFAULT now(),
  note text NOT NULL DEFAULT ''
);
INSERT INTO core.beta_features (id, enabled, decided_by, note) VALUES
  ('service_policies', true, 'user-decision-2026-12-10', 'Gateway 서비스 정책(개인정보 가리기)'),
  ('registered_scorers', true, 'user-decision-2026-12-10', 'MLflow 등록 스코어러(운영 모니터링)'),
  ('ai_search_eval', true, 'user-decision-2026-12-10', 'AI Search 검색 품질 평가')
ON CONFLICT (id) DO NOTHING;
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS core.beta_features")
    for c in ("pii_action", "pii_classifiers", "user_tokens_per_min"):
        op.execute(f"ALTER TABLE core.policy_tiers DROP COLUMN IF EXISTS {c}")
