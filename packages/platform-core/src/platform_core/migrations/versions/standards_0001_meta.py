"""standards branch — 템플릿 · 하네스 프로필 목록 메타 (관리 콘솔 › 템플릿 · 하네스 프로필, ui-plan-v2 5.14 · 6.3)

원본은 UC 볼륨의 YAML 버전 파일(`…/artifacts/standards/{templates,harness-profiles}/<id>/v0001.yaml`)이고,
여기에는 목록 · 공개 범위 · 인증 · 게시 버전 · 적용 과제만 둔다 (템플릿 본문 · 프로필 값의 사본 없음).

native 없음: Databricks 에 "에이전트 시작 템플릿" · "하네스 실행 한도 묶음" 객체가 없다.

Revision ID: standards_0001
Revises: 0001_slice
"""
from alembic import op

revision = "standards_0001"
down_revision = "0001_slice"
branch_labels = ("standards",)
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS builder.std_templates (
  id text PRIMARY KEY,
  scope text NOT NULL CHECK (scope IN ('platform','project')),
  project_id uuid,
  kind text NOT NULL DEFAULT 'spec' CHECK (kind IN ('spec','code')),
  name text NOT NULL,
  category text NOT NULL DEFAULT '',
  description text NOT NULL DEFAULT '',
  visibility text NOT NULL DEFAULT 'all' CHECK (visibility IN ('all','project','groups')),
  groups text[] NOT NULL DEFAULT '{}',
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
  certified boolean NOT NULL DEFAULT false,
  certified_by text, certified_at timestamptz,
  latest_version int NOT NULL DEFAULT 1,
  published_version int,
  volume_dir text NOT NULL,
  source text NOT NULL DEFAULT 'blank',
  created_by text NOT NULL, updated_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS std_templates_scope ON builder.std_templates (scope, project_id, status);

CREATE TABLE IF NOT EXISTS builder.std_profiles (
  id text PRIMARY KEY,
  label text NOT NULL,
  description text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','published','archived')),
  latest_version int NOT NULL DEFAULT 1,
  published_version int,
  projects text[] NOT NULL DEFAULT '{}',
  volume_dir text NOT NULL,
  source text NOT NULL DEFAULT 'blank',
  created_by text NOT NULL, updated_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS builder.std_profiles; DROP TABLE IF EXISTS builder.std_templates;")
