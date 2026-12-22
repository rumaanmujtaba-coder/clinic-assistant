"""Front desk removes a patient from the waitlist (owner item, 2026-12-22): the staff-only
reason, append-only.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-22
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0020_waitlist_removals_up.sql")


def downgrade() -> None:
    run_sql_file("0020_waitlist_removals_down.sql")
