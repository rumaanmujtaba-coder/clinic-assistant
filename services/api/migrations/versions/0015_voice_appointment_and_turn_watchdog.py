"""Voice appointment offers and the no-silence turn watchdog events (ADR 0026 §6, §11).

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-08
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0015_voice_appointment_and_turn_watchdog_up.sql")


def downgrade() -> None:
    run_sql_file("0015_voice_appointment_and_turn_watchdog_down.sql")
