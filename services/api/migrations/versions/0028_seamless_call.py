"""ADR 0041: one offer kind for "Did you say Friday?" (clarify_heard) and one call event kind:
silent_end (a silent call was ended politely, with one callback-queue entry).

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-29
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0028_seamless_call_up.sql")


def downgrade() -> None:
    run_sql_file("0028_seamless_call_down.sql")
