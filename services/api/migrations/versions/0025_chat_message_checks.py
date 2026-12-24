"""C-f (owner chat test 2026-12-23, ADR 0038 §5): the safety checks that ran on each patient
message (codes only, append-only), readable by staff.

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-24
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0025_chat_message_checks_up.sql")


def downgrade() -> None:
    run_sql_file("0025_chat_message_checks_down.sql")
