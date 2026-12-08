"""Voice call event kinds for keypad, identity and staff takeover (Phase 7 part 2, ADR 0026).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-08
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0014_voice_call_events_kinds_up.sql")


def downgrade() -> None:
    run_sql_file("0014_voice_call_events_kinds_down.sql")
