"""L-2 (ADR 0039 §5): the staff login lockout (indexes + a count-only SECURITY DEFINER function
over the append-only audit log); K-2 (ADR 0039 §8): two call offer kinds for keypad booking by
kind of doctor and day.

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-24
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0026_lockout_keypad_offers_up.sql")


def downgrade() -> None:
    run_sql_file("0026_lockout_keypad_offers_down.sql")
