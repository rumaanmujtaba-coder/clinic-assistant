"""Guard B flags per chat turn: re-ask, two consecutive -> staff (owner decision, ADR 0023 §8).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-07
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0012_chat_guard_flags_up.sql")


def downgrade() -> None:
    run_sql_file("0012_chat_guard_flags_down.sql")
