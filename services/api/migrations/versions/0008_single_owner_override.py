"""Single-owner template override, withdrawal, deactivation (ADR 0018 §8.6-8.8, H03-C9).

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-07
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0008_single_owner_override_up.sql")


def downgrade() -> None:
    run_sql_file("0008_single_owner_override_down.sql")
