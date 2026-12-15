"""Alembic migrations, run at shell-app start under a Postgres advisory lock (plan 5.2).

The shell app SP must create the schemas so it becomes their owner — never run these locally
against the production branch first.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Engine

LOCK_ID = 42
HERE = Path(__file__).resolve().parent


def alembic_config(engine: Engine | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(HERE))
    cfg.set_main_option("version_table_schema", "core")
    if engine is not None:
        cfg.attributes["engine"] = engine
    return cfg


def upgrade_head(engine: Engine, grants: dict[str, list[str]] | None = None) -> str:
    """Upgrade **all heads** under ``pg_advisory_lock`` and return the applied revisions ("a,b,…").

    Extension rule: a module adds ``versions/<module>_0001_*.py`` with ``down_revision = "0001_slice"`` and a unique
    ``branch_labels = ("<module>",)`` — several heads are allowed and all are applied at shell start."""
    with engine.connect() as conn:
        conn.execute(text("SELECT pg_advisory_lock(:k)"), {"k": LOCK_ID})
        try:
            conn.execute(text("CREATE SCHEMA IF NOT EXISTS core"))
            conn.commit()
            cfg = alembic_config()
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "heads")
            conn.commit()
            revs = conn.execute(text("SELECT version_num FROM core.alembic_version ORDER BY 1")).scalars().all()
            rev = ",".join(revs)
        finally:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": LOCK_ID})
            conn.commit()
    return rev
