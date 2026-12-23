"""Clinician-approved bilingual after-visit summary (own feature 2; ADR 0007 (a), ADR 0034):
visit summaries, per-language texts with their own draft -> approved state machine, and the
delivery link on patient messages.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-23
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0022_after_visit_summary_up.sql")


def downgrade() -> None:
    run_sql_file("0022_after_visit_summary_down.sql")
