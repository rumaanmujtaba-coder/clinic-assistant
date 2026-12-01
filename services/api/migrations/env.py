"""Alembic environment: SQL-first migrations, executed as the superuser from deploy/.env."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from services.api.settings import get_settings

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def _url():  # noqa: ANN202 - str | sqlalchemy URL
    explicit = config.attributes.get("url")
    if explicit is not None:
        return explicit
    db = context.get_x_argument(as_dictionary=True).get("db")
    return get_settings().sqlalchemy_url("superuser", db)


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection, target_metadata=None, transaction_per_migration=True
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (SQL script) mode is not supported for this project.")
run_migrations_online()
