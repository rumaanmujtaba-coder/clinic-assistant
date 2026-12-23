"""Patient-ended web chats (owner item A-10, ADR 0035): an append-only end event per conversation.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-23
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0023_chat_end_events_up.sql")


def downgrade() -> None:
    run_sql_file("0023_chat_end_events_down.sql")
