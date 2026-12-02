"""Phase 5 safety core: templates in the database with approval rules, slot-type allowlist,
guard models, two-person approval, escalation severity `review` (ADR 0013).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-02
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0005_safety_core_up.sql")


def downgrade() -> None:
    run_sql_file("0005_safety_core_down.sql")
