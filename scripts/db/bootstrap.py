"""Create the service login roles with passwords from deploy/.env, then migrate.

    uv run python -m scripts.db.bootstrap                 # roles + `alembic upgrade head`
    uv run python -m scripts.db.bootstrap --roles-only
    uv run python -m scripts.db.bootstrap --seed-profile  # + the seed-only path (dev/test only)

The production profile is `alembic upgrade head` only. The seed profile (clinic.seed_transition,
ADR 0010 §9) is applied separately and is refused when CLINIC_DEPLOY_PROFILE=production.

Passwords are sent as SCRAM-SHA-256 verifiers computed here, so the plaintext never reaches the
server (or its logs). Nothing secret is printed (CLAUDE.md rules 12 and 14).
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import secrets
from pathlib import Path

import psycopg
from psycopg import sql

from scripts.db.envfile import PLACEHOLDER
from services.api.settings import Settings, get_settings

SERVICE_ROLES = ("clinic_app", "clinic_worker")


def scram_verifier(password: str, iterations: int = 4096) -> str:
    salt = secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
    b64 = base64.b64encode
    return (
        f"SCRAM-SHA-256${iterations}:{b64(salt).decode()}"
        f"${b64(stored_key).decode()}:{b64(server_key).decode()}"
    )


def ensure_roles(settings: Settings) -> None:
    passwords = {
        settings.clinic_app_db_user: settings.clinic_app_db_password.get_secret_value(),
        settings.clinic_worker_db_user: settings.clinic_worker_db_password.get_secret_value(),
    }
    with psycopg.connect(**settings.conn_kwargs("superuser", "postgres"), autocommit=True) as conn:
        exists = conn.execute("SELECT 1 FROM pg_roles WHERE rolname = 'clinic_owner'").fetchone()
        if not exists:
            conn.execute("CREATE ROLE clinic_owner NOLOGIN")
        for role, password in passwords.items():
            if role not in SERVICE_ROLES:
                raise SystemExit(f"unexpected role name {role!r} in deploy/.env")
            if not password or password == PLACEHOLDER:
                raise SystemExit("service role password missing: run scripts.db.init_env")
            ident = sql.Identifier(role)
            if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone():
                conn.execute(sql.SQL("CREATE ROLE {} NOLOGIN").format(ident))
            conn.execute(
                sql.SQL(
                    "ALTER ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS "
                    "CONNECTION LIMIT 40 PASSWORD {}"
                ).format(ident, sql.Literal(scram_verifier(password)))
            )


def rotate_superuser(settings: Settings) -> None:
    from scripts.db.envfile import generate_secret, set_values

    new_password = generate_secret()
    with psycopg.connect(**settings.conn_kwargs("superuser", "postgres"), autocommit=True) as conn:
        conn.execute(
            sql.SQL("ALTER ROLE {} PASSWORD {}").format(
                sql.Identifier(settings.postgres_superuser),
                sql.Literal(scram_verifier(new_password)),
            )
        )
    set_values({"POSTGRES_SUPERUSER_PASSWORD": new_password})
    print("superuser password rotated (value stored in deploy/.env, not shown)")


def ensure_database(settings: Settings, name: str) -> None:
    with psycopg.connect(**settings.conn_kwargs("superuser", "postgres"), autocommit=True) as conn:
        if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
        for role in SERVICE_ROLES:
            conn.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(name), sql.Identifier(role)
                )
            )


def migrate(settings: Settings, db: str, revision: str = "head") -> None:
    from alembic import command
    from alembic.config import Config

    from services.api.settings import REPO

    cfg = Config(str(REPO / "services" / "api" / "alembic.ini"))
    cfg.attributes["url"] = settings.sqlalchemy_url("superuser", db)
    command.upgrade(cfg, revision)


SEED_SQL_DIR = Path(__file__).resolve().parents[2] / "services" / "api" / "migrations" / "seed"


class SeedProfileRefused(RuntimeError):
    """The seed profile was requested where it must never exist (production)."""


def apply_seed_profile(settings: Settings, db: str) -> None:
    """Install the seed-only transition path (ADR 0010 §9). Never in production."""
    if settings.clinic_deploy_profile == "production":
        raise SeedProfileRefused(
            "the seed profile (clinic.seed_transition) is never applied in production"
        )
    sql_text = (SEED_SQL_DIR / "seed_transition_up.sql").read_text(encoding="utf-8")
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        conn.execute(sql_text.encode())


def remove_seed_profile(settings: Settings, db: str) -> None:
    sql_text = (SEED_SQL_DIR / "seed_transition_down.sql").read_text(encoding="utf-8")
    with psycopg.connect(**settings.conn_kwargs("superuser", db), autocommit=True) as conn:
        conn.execute(sql_text.encode())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--roles-only", action="store_true")
    parser.add_argument(
        "--rotate-superuser",
        action="store_true",
        help="generate a new superuser password, apply it, and store it in deploy/.env",
    )
    parser.add_argument(
        "--seed-profile",
        action="store_true",
        help="also install the seed-only transition path (dev/test only; refused in production)",
    )
    args = parser.parse_args()
    settings = get_settings()
    if args.rotate_superuser:
        rotate_superuser(settings)
        get_settings.cache_clear()
        settings = get_settings()
    ensure_roles(settings)
    ensure_database(settings, settings.clinic_db_name)
    if not args.roles_only:
        migrate(settings, settings.clinic_db_name)
        if args.seed_profile:
            apply_seed_profile(settings, settings.clinic_db_name)
    print(
        "bootstrap done (roles, database grants" + ("" if args.roles_only else ", migrations") + ")"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
