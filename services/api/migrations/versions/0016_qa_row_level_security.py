"""Row-level security for the clinician Q&A reader (H06-C1; ADR 0027 §8.1, owner 2026-12-07).

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-08
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0016_qa_row_level_security_up.sql")


def downgrade() -> None:
    run_sql_file("0016_qa_row_level_security_down.sql")
