"""ADR 0040: one offer kind for "Did you mean Dr X?" (clarify_doctor) and three call event kinds:
barge_mode (spoken barge-in switched on / off), reply_held (a reply waited for the caller to
finish speaking) and asr_prompt (Whisper was primed with the clinic's words for this call).

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-24
"""

from services.api.migrations.sqlfile import run_sql_file

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    run_sql_file("0027_nlu_clarify_barge_mode_up.sql")


def downgrade() -> None:
    run_sql_file("0027_nlu_clarify_barge_mode_down.sql")
