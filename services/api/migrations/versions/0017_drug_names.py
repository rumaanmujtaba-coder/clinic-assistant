"""Drug names (Phase 14, ADR 0029): the formulary-only `drug_name` slot type, confined to the one
voice read-back template, and the drug-name correction stored with each patient transcript line.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-08
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0017_drug_names_up.sql")


def downgrade() -> None:
    run_sql_file("0017_drug_names_down.sql")
