"""Remove the seed-only transition path from the production chain (it is a separate profile).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-01
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0004_seed_profile_split_up.sql")


def downgrade() -> None:
    run_sql_file("0004_seed_profile_split_down.sql")
