"""Run a migration .sql file as one script on the migration connection."""

from __future__ import annotations

from pathlib import Path

from alembic import op

SQL_DIR = Path(__file__).resolve().parent / "sql"


def run_sql_file(name: str) -> None:
    sql = (SQL_DIR / name).read_text(encoding="utf-8")
    # Use the raw psycopg connection: no parameters, so the script runs as-is (no ':name' or
    # '%' interpretation) and multiple statements are allowed.
    op.get_bind().connection.driver_connection.execute(sql)
