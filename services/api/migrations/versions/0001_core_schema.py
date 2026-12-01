"""Core schema: records, artifacts (draft -> approved in the DB), escalations, audit chain.

Revision ID: 0001
Revises:
Create Date: 2026-12-01
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0001_core_up.sql")


def downgrade() -> None:
    run_sql_file("0001_core_down.sql")
