"""Backend settings. Values come from the environment or the gitignored deploy/.env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

REPO = Path(__file__).resolve().parents[2]

DbRole = Literal["app", "worker", "superuser"]
DeployProfile = Literal["dev", "test", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO / "deploy" / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    clinic_db_host: str = "127.0.0.1"
    clinic_db_port: int = 25432
    clinic_db_name: str = "clinic"
    postgres_superuser: str = "clinic_admin"
    postgres_superuser_password: SecretStr = SecretStr("")
    clinic_app_db_user: str = "clinic_app"
    clinic_app_db_password: SecretStr = SecretStr("")
    clinic_worker_db_user: str = "clinic_worker"
    clinic_worker_db_password: SecretStr = SecretStr("")

    clinic_valkey_host: str = "127.0.0.1"
    clinic_valkey_port: int = 26379
    valkey_password: SecretStr = SecretStr("")

    clinic_session_ttl_minutes: int = 480

    # Patient-page "assistant limited" banner (ADR 0021): an on-premises AI health URL probed
    # with a 0.5 s timeout. Empty (the default in part 2a, which has no patient chat) = limited.
    clinic_ai_health_url: str = ""

    # Owner item A-3 (2026-12-23): a web chat with no message for this many minutes is shown to
    # staff as "Ended" (take-over and staff sends refused; "Call patient" / "Add to callback
    # queue" offered instead). Derived, not stored: a new patient message re-activates the chat.
    # Calls end on hang-up (voice_call_events 'call_ended') and stay ended.
    clinic_chat_idle_end_minutes: int = Field(default=30, ge=1, le=1440)

    # ADR 0010 §9: 'production' refuses the seed profile (clinic.seed_transition).
    clinic_deploy_profile: DeployProfile = "dev"

    def _credentials(self, role: DbRole) -> tuple[str, SecretStr]:
        if role == "app":
            return self.clinic_app_db_user, self.clinic_app_db_password
        if role == "worker":
            return self.clinic_worker_db_user, self.clinic_worker_db_password
        # superuser: migrations and operator scripts only, never a running service
        return self.postgres_superuser, self.postgres_superuser_password

    def conn_kwargs(self, role: DbRole, db: str | None = None) -> dict[str, object]:
        """psycopg keyword arguments. Keywords (not a DSN string) keep the password out of
        every error message."""
        user, password = self._credentials(role)
        return {
            "host": self.clinic_db_host,
            "port": self.clinic_db_port,
            "dbname": db or self.clinic_db_name,
            "user": user,
            "password": password.get_secret_value(),
        }

    def sqlalchemy_url(self, role: DbRole, db: str | None = None) -> URL:
        """SQLAlchemy URL object (its repr/str mask the password)."""
        user, password = self._credentials(role)
        return URL.create(
            "postgresql+psycopg",
            username=user,
            password=password.get_secret_value(),
            host=self.clinic_db_host,
            port=self.clinic_db_port,
            database=db or self.clinic_db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
