"""Synthetic population support: fake-ID patterns, formulary, vitals, medications, seed path.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-01
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0002_population_up.sql")


def downgrade() -> None:
    run_sql_file("0002_population_down.sql")
