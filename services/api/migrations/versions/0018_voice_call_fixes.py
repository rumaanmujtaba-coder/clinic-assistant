"""Voice call fixes (ADR 0030): "[unclear audio]" flag on caller lines, new call event kinds,
and the append-only callback-queue outcomes.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-22
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0018_voice_call_fixes_up.sql")


def downgrade() -> None:
    run_sql_file("0018_voice_call_fixes_down.sql")
