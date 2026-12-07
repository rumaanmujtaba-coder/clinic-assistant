"""Voice calls (Phase 7 part 2, ADR 0026): voice conversations + append-only call events.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-07
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0013_voice_calls_up.sql")


def downgrade() -> None:
    run_sql_file("0013_voice_calls_down.sql")
