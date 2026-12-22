"""Call / chat parity (owner 2026-12-22, ADR 0032): read-back offers before booking and
cancelling by voice; the "consent key before the question was heard" call event (V-1).

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-22
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0021_call_parity_up.sql")


def downgrade() -> None:
    run_sql_file("0021_call_parity_down.sql")
