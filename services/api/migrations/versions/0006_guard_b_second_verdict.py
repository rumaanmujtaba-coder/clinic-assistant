"""Phase 5 part 2: guard B registered as a stage-1 guard model, second approval verdict (A)
recorded on the template version (ADR 0018).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-04
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0006_guard_b_second_verdict_up.sql")


def downgrade() -> None:
    run_sql_file("0006_guard_b_second_verdict_down.sql")
