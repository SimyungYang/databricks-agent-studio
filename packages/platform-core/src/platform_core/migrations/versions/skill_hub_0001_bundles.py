"""skill_hub branch — 스킬 묶음 (UI v2 스킬 목록 › 묶음 탭 · 스킬 고르기 창, ui-plan-v2 5.10 · 6.3)

bundles: a curated set of skills that are used together (e.g. 문서 Q&A 기본 = 근거 인용 + 표로 정리 + 되묻기).
Standard bundles (project_id NULL) are made by platform admins; project bundles by that project's owners.
Bundles shipped with the app (code constants) are merged in at read time and are not stored here.

native 없음: UC Skills 에는 스킬 묶음(함께 쓰는 세트) 객체가 없어 이름 · 설명 · 스킬 참조만 앱에 둔다 (스킬 본문 · 메타는 UC Skill 원본).

Revision ID: skill_hub_0001
Revises: 0001_slice
"""
from alembic import op

revision = "skill_hub_0001"
down_revision = "0001_slice"
branch_labels = ("skill_hub",)
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS skills.bundles (
  id uuid PRIMARY KEY,
  name text NOT NULL,
  description text NOT NULL DEFAULT '',
  skill_refs text[] NOT NULL DEFAULT '{}',
  target text NOT NULL DEFAULT '',
  project_id uuid,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','archived')),
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS skill_bundles_project ON skills.bundles (project_id, status);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS skills.bundles;")
