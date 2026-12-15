"""projects branch — 과제 등록 신청 속성 (T190B, 구현 3차)

project_attrs: what the registration form asks that Databricks has no record of before approval —
department (과제 속성 → UC tag agent_studio_dept after provisioning), requested monthly budget (목록가 USD — 계정 예산 기준, 트랙 H 계약), expected users,
requested sensitivity tier, people to invite once ready, and the admin's approval values (tier · model · budget · memo).
The enforced state (groups · schema · model service · tags · budget) stays in Databricks; this row is the request.

Revision ID: projects_0001
Revises: 0001_slice
"""
from alembic import op

revision = "projects_0001"
down_revision = "0001_slice"
branch_labels = ("projects",)

DDL = r"""
CREATE TABLE IF NOT EXISTS core.project_attrs (
  project_id uuid PRIMARY KEY REFERENCES core.projects(id) ON DELETE CASCADE,
  dept text NOT NULL DEFAULT '',
  budget_usd numeric(14,2),
  expected_users text NOT NULL DEFAULT '',
  sens text NOT NULL DEFAULT '',
  invite jsonb NOT NULL DEFAULT '[]',
  approval jsonb NOT NULL DEFAULT '{}',
  updated_by text NOT NULL DEFAULT '',
  updated_at timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS core.project_attrs")
