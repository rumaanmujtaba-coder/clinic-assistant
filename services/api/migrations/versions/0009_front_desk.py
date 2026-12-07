"""Non-AI front desk: waitlist offers, staff alerts, staff messages, web sessions (ADR 0021).

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-07
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0009_front_desk_up.sql")


def downgrade() -> None:
    run_sql_file("0009_front_desk_down.sql")
