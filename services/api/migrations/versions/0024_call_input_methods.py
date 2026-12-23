"""Browser-call input (owner decision 2026-12-23, ADR 0036): typed / key patient lines are marked
at insert; call events for push-to-talk mode and typed turns.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-23
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0024_call_input_methods_up.sql")


def downgrade() -> None:
    run_sql_file("0024_call_input_methods_down.sql")
