"""hub_access branch — 접근 요청 · 외부 A2A 에이전트 (UI v2, ui-plan-v2 6.3)

access_requests: a hub user asks to use an agent; the agent's project owners decide. Approval adds the requester
to the project users group through the existing members API (provisioner Job) — the row keeps the job link.
pins: a user's 즐겨찾기 (sidebar · hub card pin).
external_agents: an outside A2A agent registered by a project owner or admin (agent card read once at register).

Revision ID: hub_access_0001
Revises: 0001_slice
"""
from alembic import op

revision = "hub_access_0001"
down_revision = "0001_slice"
branch_labels = ("hub_access",)

DDL = r"""
CREATE TABLE IF NOT EXISTS hub.access_requests (
  id uuid PRIMARY KEY,
  agent_id uuid NOT NULL,
  project_key text NOT NULL,
  requester text NOT NULL,
  reason text NOT NULL,
  period_days int,
  status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected','cancelled')),
  decided_by text, decided_at timestamptz, comment text,
  job_run_id uuid,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS access_requests_agent ON hub.access_requests (agent_id, status);
CREATE INDEX IF NOT EXISTS access_requests_requester ON hub.access_requests (requester, created_at DESC);

CREATE TABLE IF NOT EXISTS hub.external_agents (
  id uuid PRIMARY KEY,
  name text NOT NULL,
  display_name text NOT NULL,
  description text NOT NULL DEFAULT '',
  provider text NOT NULL DEFAULT '',
  card_url text NOT NULL UNIQUE,
  card jsonb NOT NULL DEFAULT '{}',
  project_key text,
  category text,
  allowed_groups text[] NOT NULL DEFAULT '{}',
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','retired')),
  created_by text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS hub.pins (
  user_email text NOT NULL,
  target_type text NOT NULL DEFAULT 'agent' CHECK (target_type IN ('agent','external')),
  target_id text NOT NULL,
  position int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_email, target_type, target_id)
);
"""


def upgrade() -> None:
    op.execute(DDL)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS hub.pins")
    op.execute("DROP TABLE IF EXISTS hub.external_agents")
    op.execute("DROP TABLE IF EXISTS hub.access_requests")
