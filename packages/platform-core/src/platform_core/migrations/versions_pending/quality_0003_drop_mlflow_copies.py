"""quality branch — drop app copies whose 원본 is MLflow (N84 · N87)

- quality.scorers.monitor_state · sample_rate · filter_string → 원본 = MLflow registered scorers (``list_scorers``:
  status · sample rate · filter). The row keeps the recipe, gate settings, the register job in flight and its error.
- quality.datasets.row_count → 원본 = MLflow evaluation dataset records (UC table).
The shell stopped reading/writing these columns first (they have defaults), so this drop can run any time later.
Irreversible column drop → needs the lead's approval before it moves to ``versions/``.

Revision ID: quality_0003
Revises: quality_0002g
"""
from alembic import op

revision = "quality_0003"
down_revision = "quality_0002g"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for c in ("monitor_state", "sample_rate", "filter_string"):
        op.execute(f"ALTER TABLE quality.scorers DROP COLUMN IF EXISTS {c}")
    op.execute("ALTER TABLE quality.datasets DROP COLUMN IF EXISTS row_count")


def downgrade() -> None:
    op.execute("ALTER TABLE quality.scorers ADD COLUMN IF NOT EXISTS monitor_state text NOT NULL DEFAULT 'off'")
    op.execute("ALTER TABLE quality.scorers ADD COLUMN IF NOT EXISTS sample_rate double precision")
    op.execute("ALTER TABLE quality.scorers ADD COLUMN IF NOT EXISTS filter_string text")
    op.execute("ALTER TABLE quality.datasets ADD COLUMN IF NOT EXISTS row_count int NOT NULL DEFAULT 0")
