"""hub_access branch — 게시 요청 · 허브 공식 (구현 3차 T190D, 설계 결정 "허브 = 공식 에이전트")

publish_requests: 공개 범위 넓히기 · 새 버전 게시(kind=publish — 과제 오너 승인 뒤 게시 Job) 와
허브 공식 게시(kind=official — 기준 자동 점검 → 과제 오너 → 관리자). 자기 요청은 다른 과제 오너 · 관리자가 승인.
official_agents: 허브 공식 목록 (담당 팀 · 담당자 · 기간). 관리자 · 과제 오너가 내리면 status=retired.

Native 근거: Databricks 에 "이 플랫폼이 승인한 게시 · 공식 목록" 이 없음(UC agent services 는 등록부일 뿐 승인 흐름 ·
기간 · 담당 팀이 없음). 실제 공개는 native — 게시 Job 이 에이전트 앱 CAN_USE(Apps 권한)를 과제 그룹에 줌.

Revision ID: hub_access_0002
Revises: hub_access_0001
"""
from alembic import op

revision = "hub_access_0002"
down_revision = "hub_access_0001"
branch_labels = None
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS hub.publish_requests (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL,
  project_key text NOT NULL,
  kind text NOT NULL CHECK (kind IN ('publish','official')),
  version_id uuid,
  semver text,
  requester text NOT NULL,
  memo text,
  status text NOT NULL DEFAULT 'pending_owner'
    CHECK (status IN ('pending_owner','pending_admin','approved','rejected','cancelled')),
  checks jsonb NOT NULL DEFAULT '[]',
  meta jsonb NOT NULL DEFAULT '{}',
  owner_by text, owner_at timestamptz,
  admin_by text, admin_at timestamptz,
  decided_by text, decided_at timestamptz, comment text,
  job_run_id uuid,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS publish_requests_agent ON hub.publish_requests (agent_id, created_at DESC);
CREATE INDEX IF NOT EXISTS publish_requests_status ON hub.publish_requests (status, created_at DESC);

CREATE TABLE IF NOT EXISTS hub.official_agents (
  agent_id uuid PRIMARY KEY,
  status text NOT NULL DEFAULT 'official' CHECK (status IN ('official','retired')),
  team text NOT NULL,
  contact text,
  since date NOT NULL DEFAULT current_date,
  until date,
  request_id uuid,
  approved_by text,
  retired_by text, retired_at timestamptz, retire_reason text,
  updated_at timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS hub.official_agents")
    op.execute("DROP TABLE IF EXISTS hub.publish_requests")
