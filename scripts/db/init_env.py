"""Create deploy/.env from deploy/.env.example, generating every CHANGE_ME secret.

Idempotent: existing values are kept. Secret values are never printed (CLAUDE.md rule 12/14).

    uv run python -m scripts.db.init_env
"""

from __future__ import annotations

import shutil

from scripts.db.envfile import (
    ENV_PATH,
    EXAMPLE_PATH,
    PLACEHOLDER,
    generate_secret,
    read_env,
    set_values,
)


def main() -> int:
    if not ENV_PATH.exists():
        shutil.copyfile(EXAMPLE_PATH, ENV_PATH)
    todo = [k for k, v in read_env().items() if v == PLACEHOLDER]
    if todo:
        set_values({k: generate_secret() for k in todo})
    print(f"deploy/.env ready ({len(todo)} secret(s) generated; values not shown).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
