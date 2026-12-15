"""connectors branch — 변경 데이터 피드(Lakebase CDF) 준비: 모든 connectors 표에 REPLICA IDENTITY FULL.

Lakebase CDF (Public Preview) streams a whole Postgres schema into Unity Catalog Delta history tables
(``lb_<table>_history``) for analysis · audit — 리드 결정 2026-12-11 (방안 A). CDF needs the before/after row image,
so every table in the schema needs REPLICA IDENTITY FULL. The feed itself is a Lakebase config (``create-cdf-config``),
made once per branch by the deployer.

Revision ID: connectors_0003
Revises: connectors_0002
"""
from alembic import op

revision = "connectors_0003"
down_revision = "connectors_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for t in ("requests", "pools", "pool_accounts", "pool_usage"):
        op.execute(f"ALTER TABLE connectors.{t} REPLICA IDENTITY FULL")


def downgrade() -> None:
    for t in ("requests", "pools", "pool_accounts", "pool_usage"):
        op.execute(f"ALTER TABLE connectors.{t} REPLICA IDENTITY DEFAULT")
