"""admin branch — 설정 항목 종류 · 상태 넓히기 (T190H2). 기존 행은 그대로 맞는 값이라 넓히기만 한다 (멱등).

새 종류: guard_set (가드레일 세트 원본 — 과제 스키마에 거는 Unity Gateway 서비스 정책 묶음) ·
user_rules (사용자 규칙 — 접근 허용 · 사람 한 명당 기본 한도 · 미접속 표시) ·
budget_req (예산 변경 요청 — 작업함 budget_change, 상태 pending · approved · rejected · canceled).
열 · 표는 더하거나 지우지 않고 CHECK 두 개만 더 넓은 목록으로 바꾼다.

Revision ID: admin_0002
Revises: admin_0001
"""
from alembic import op

revision = "admin_0002"
down_revision = "admin_0001"
branch_labels = None
depends_on = None

DDL = r"""
ALTER TABLE core.admin_items DROP CONSTRAINT IF EXISTS admin_items_kind_check;
ALTER TABLE core.admin_items ADD CONSTRAINT admin_items_kind_check
  CHECK (kind IN ('notice','approval_rule','defaults','guard_set','user_rules','budget_req'));
ALTER TABLE core.admin_items DROP CONSTRAINT IF EXISTS admin_items_status_check;
ALTER TABLE core.admin_items ADD CONSTRAINT admin_items_status_check
  CHECK (status IN ('draft','published','archived','pending','approved','rejected','canceled'));
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    pass
