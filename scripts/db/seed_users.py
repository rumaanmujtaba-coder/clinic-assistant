"""Create one seed user per role (plus a synthetic patient record for the patient user).

    uv run python -m scripts.db.seed_users [--db NAME]

Passwords are generated here and written ONLY to the gitignored deploy/.env as
SEED_<ROLE>_PASSWORD. They are never printed or logged. Idempotent: existing users are left alone.
All patient data is synthetic (CLAUDE.md rule 6): MRN prefixed "SYN-", synthetic = true.
"""

from __future__ import annotations

import argparse
import json

import psycopg

from scripts.db.envfile import PLACEHOLDER, generate_secret, read_env, set_values
from services.api.security import hash_password
from services.api.settings import get_settings

SEED_USERS = (
    # (role, username, display name)
    ("front_desk", "frontdesk", "Front Desk (seed)"),
    ("nurse", "nurse", "Nurse (seed)"),
    ("clinician", "clinician", "Clinician (seed)"),
    ("admin", "admin", "Administrator (seed)"),
    ("patient", "patient.syn000001", "Synthetic Patient (seed)"),
)
SEED_PATIENT = {
    "mrn": "SYN-000001",
    "given_name": "Ayesha",
    "family_name": "Synthetic",
    "date_of_birth": "1980-01-01",
    "sex": "female",
    "phone": "+920000000001",
    "preferred_language": "ur",
}


def env_key(role: str) -> str:
    return f"SEED_{role.upper()}_PASSWORD"


def seed(conn: psycopg.Connection) -> list[str]:
    """Returns the roles that were created (never passwords)."""
    env = read_env()
    created: list[str] = []
    new_secrets: dict[str, str] = {}
    with conn.transaction():
        conn.execute("SET search_path = clinic")
        for role, username, display in SEED_USERS:
            if conn.execute("SELECT 1 FROM users WHERE username = %s", (username,)).fetchone():
                continue
            password = env.get(env_key(role))
            if not password or password == PLACEHOLDER:
                password = generate_secret()
                new_secrets[env_key(role)] = password
            patient_id = None
            if role == "patient":
                row = conn.execute(
                    "SELECT id FROM patients WHERE mrn = %s", (SEED_PATIENT["mrn"],)
                ).fetchone()
                if row:
                    patient_id = row[0]
                else:
                    cols = ", ".join(SEED_PATIENT)
                    vals = ", ".join(["%s"] * len(SEED_PATIENT))
                    patient_id = conn.execute(
                        f"INSERT INTO patients ({cols}) VALUES ({vals}) RETURNING id",  # noqa: S608
                        tuple(SEED_PATIENT.values()),
                    ).fetchone()[0]
            user_id = conn.execute(
                "INSERT INTO users (username, password_hash, role, display_name, patient_id) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (username, hash_password(password), role, display, patient_id),
            ).fetchone()[0]
            if role == "clinician":
                conn.execute(
                    "INSERT INTO providers (display_name, specialty, user_id) VALUES (%s, %s, %s)",
                    ("Dr Seed (synthetic)", "general_practice", user_id),
                )
            conn.execute(
                "INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, "
                "details) VALUES ('system', 'seed_users', 'user.created', 'user', %s, %s)",
                (str(user_id), json.dumps({"role": role})),
            )
            created.append(role)
    if new_secrets:
        set_values(new_secrets)
    return created


def main() -> int:
    parser = argparse.ArgumentParser(description="Create seed users (passwords -> deploy/.env).")
    parser.add_argument("--db", help="database name (default: CLINIC_DB_NAME)")
    args = parser.parse_args()
    with psycopg.connect(**get_settings().conn_kwargs("superuser", args.db)) as conn:
        created = seed(conn)
    print(
        f"seed users created: {', '.join(created) or 'none (already present)'}; "
        "passwords are in deploy/.env (not shown)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
