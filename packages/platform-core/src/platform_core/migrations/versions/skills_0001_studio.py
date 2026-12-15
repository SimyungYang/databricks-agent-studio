"""skills branch — skill studio (versions · tests · state) + tool registry

The original of a skill is the UC Skill (Unity Catalog) and of a tool the UC MCP service / UC function.
These tables only keep the studio's state and history: drafts, frozen versions, test runs, review state,
and which tools a project registered through the shell.

Revision ID: skills_0001
Revises: 0001_slice
"""
from alembic import op

revision = "skills_0001"
down_revision = "0001_slice"
branch_labels = ("skills",)

DDL = r"""
ALTER TABLE skills.skills ADD COLUMN IF NOT EXISTS name text;
ALTER TABLE skills.skills ADD COLUMN IF NOT EXISTS draft jsonb;
ALTER TABLE skills.skills ADD COLUMN IF NOT EXISTS published_version text;
ALTER TABLE skills.skills ADD COLUMN IF NOT EXISTS created_by text;
ALTER TABLE skills.skills ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();
ALTER TABLE skills.skills ADD COLUMN IF NOT EXISTS updated_at timestamptz NOT NULL DEFAULT now();

CREATE TABLE IF NOT EXISTS skills.skill_versions (
  id uuid PRIMARY KEY,
  skill_id uuid NOT NULL REFERENCES skills.skills(id),
  semver text NOT NULL,
  content jsonb NOT NULL,              -- {"files": {"SKILL.md": "...", "<rel path>": "..."}}
  content_hash text NOT NULL,
  validation jsonb NOT NULL DEFAULT '{}',
  risk text NOT NULL CHECK (risk IN ('read','write','external')),
  status text NOT NULL DEFAULT 'draft'
    CHECK (status IN ('draft','in_review','certified','rejected','publishing','published','failed','deprecated')),
  test_summary jsonb,
  publish_job_run_id uuid,
  publish_result jsonb,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  certified_by text, certified_at timestamptz,
  published_at timestamptz,
  UNIQUE (skill_id, semver)
);
CREATE INDEX IF NOT EXISTS skill_versions_skill ON skills.skill_versions (skill_id, created_at DESC);

CREATE TABLE IF NOT EXISTS skills.skill_tests (
  id uuid PRIMARY KEY,
  skill_id uuid NOT NULL REFERENCES skills.skills(id),
  version_id uuid NOT NULL REFERENCES skills.skill_versions(id),
  cases jsonb NOT NULL,                -- [{"question": "...", "should_trigger": true}]
  repeats int NOT NULL DEFAULT 1,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','succeeded','failed')),
  job_run_id uuid,
  result jsonb,
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS skill_tests_version ON skills.skill_tests (version_id, created_at DESC);

CREATE TABLE IF NOT EXISTS skills.tool_registry (
  id uuid PRIMARY KEY,
  project_id uuid REFERENCES core.projects(id),
  kind text NOT NULL CHECK (kind IN ('mcp_service','uc_function')),
  full_name text UNIQUE NOT NULL,      -- catalog.schema.name (UC is the original)
  connection_name text,
  label text NOT NULL,
  description text,
  risk text NOT NULL DEFAULT 'read' CHECK (risk IN ('read','write','external')),
  auth text NOT NULL DEFAULT 'user' CHECK (auth IN ('user','app')),
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    for t in ("skills.tool_registry", "skills.skill_tests", "skills.skill_versions"):
        op.execute(f"DROP TABLE IF EXISTS {t}")
    for c in ("name", "draft", "published_version", "created_by", "created_at", "updated_at"):
        op.execute(f"ALTER TABLE skills.skills DROP COLUMN IF EXISTS {c}")
