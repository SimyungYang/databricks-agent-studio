"""skills branch — 도구 · 연결 전사 공개 요청 (설계 결정 '도구 붙이기 승인': 전사 공개만 관리자 승인)

tool_scope_requests: one row per "이 도구 · MCP · 연결을 전사에 공개" request. The 공개 범위 원본 is the UC tag
``agent_studio_scope`` on the object (나만 · 과제 = written at once); only the company-wide request waits here for a
platform admin, and approval grants EXECUTE / USE CONNECTION to ``account users`` with the admin's own identity.

native 없음: UC 에 "공개 요청 → 승인" 객체가 없어 요청 행만 앱에 둔다 (권한 · 범위 원본은 UC grant · tag).

Revision ID: skills_0002
Revises: skills_0001
"""
from alembic import op

revision = "skills_0002"
down_revision = "skills_0001"
branch_labels = None
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS skills.tool_scope_requests (
  id uuid PRIMARY KEY,
  kind text NOT NULL CHECK (kind IN ('mcp_service','uc_function','connection')),
  full_name text NOT NULL,
  project_id uuid,
  risk text NOT NULL DEFAULT 'read' CHECK (risk IN ('read','write','external')),
  reason text NOT NULL DEFAULT '',
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','cancelled')),
  requested_by text NOT NULL,
  requested_at timestamptz NOT NULL DEFAULT now(),
  decided_by text,
  decided_at timestamptz,
  comment text,
  result jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS tool_scope_requests_status ON skills.tool_scope_requests (status, requested_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS tool_scope_requests_open ON skills.tool_scope_requests (kind, full_name)
  WHERE status = 'pending';
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS skills.tool_scope_requests;")
