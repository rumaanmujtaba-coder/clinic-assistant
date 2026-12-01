"""Indexes for the main access paths (scale check).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0003_scale_indexes_up.sql")


def downgrade() -> None:
    run_sql_file("0003_scale_indexes_down.sql")
