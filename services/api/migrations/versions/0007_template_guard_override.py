"""Two-person template guard override (owner decision 2026-12-04, ADR 0018 §8, H03-C9).

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-04
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0007_template_guard_override_up.sql")


def downgrade() -> None:
    run_sql_file("0007_template_guard_override_down.sql")
