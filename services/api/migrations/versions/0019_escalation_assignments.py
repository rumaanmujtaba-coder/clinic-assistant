"""Escalation assignments (owner items E-y / E-z, 2026-12-22): the clinician an escalation is
assigned to, recorded append-only on alert_actions.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-22
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0019_escalation_assignments_up.sql")


def downgrade() -> None:
    run_sql_file("0019_escalation_assignments_down.sql")
