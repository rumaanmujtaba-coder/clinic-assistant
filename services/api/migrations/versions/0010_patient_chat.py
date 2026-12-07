"""Patient AI chat, takeover events, audited red-flag alert actions (Phase 6 part 2b, ADR 0023).

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-07
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0010_patient_chat_up.sql")


def downgrade() -> None:
    run_sql_file("0010_patient_chat_down.sql")
