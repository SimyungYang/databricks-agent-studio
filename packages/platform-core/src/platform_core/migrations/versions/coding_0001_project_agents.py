"""coding branch — 과제별 코딩 에이전트 허용 설정 (T190K, 과제 › 코딩 에이전트 탭)

One row per project: which coding agents the project allows (claude · codex · copilot), which project role groups may
use them, the default model service and how skills are delivered. Everything else is native: model / MCP / skill access
is Unity Catalog ``EXECUTE`` · ``READ_VOLUME`` on the project's services, usage is ``system.ai_gateway.usage``, the
workspace-wide default is Unity Gateway Agent configuration.

native 없음: Unity Gateway Agent configuration 은 워크스페이스에 하나만 게시되므로, 과제 단위 허용 목록 · 쓸 역할 · 기본 모델은
앱에 둔다(실제 권한 경계는 UC 권한).

Revision ID: coding_0001
Revises: 0001_slice
"""
from alembic import op

revision = "coding_0001"
down_revision = "0001_slice"
branch_labels = ("coding",)
depends_on = None

DDL = r"""
CREATE TABLE IF NOT EXISTS builder.coding_agents (
  project_id uuid PRIMARY KEY,
  agents text[] NOT NULL DEFAULT '{}',
  roles text[] NOT NULL DEFAULT '{owners,developers}',
  default_model text,
  skills_via text NOT NULL DEFAULT 'download' CHECK (skills_via IN ('download','mcp')),
  enabled boolean NOT NULL DEFAULT true,
  updated_by text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS builder.coding_agents;")
