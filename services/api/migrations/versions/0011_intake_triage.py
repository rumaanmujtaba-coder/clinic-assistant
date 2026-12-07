"""Intake answers, chat offers, intake triage + H02-C2 floor + confirm_triage (Phase 8, ADR 0024).

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-07
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0011_intake_triage_up.sql")


def downgrade() -> None:
    run_sql_file("0011_intake_triage_down.sql")
