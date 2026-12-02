"""Safety configuration: emergency numbers, clinic name and phone (ADR 0013).

Emergency numbers are configuration, never hard-coded template text. Defaults: Rescue 1122 and
Edhi 115. Override with a YAML file named by CLINIC_SAFETY_CONFIG (same shape as DEFAULTS).
The clinic name and phone below are synthetic placeholders (rule 6).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class NamedForms:
    """A system string in every language/form a template can render."""

    en: str
    ur_display: str
    ur_tts: str

    def render(self, language: str, form: str) -> str:
        if language == "en":
            return self.en
        return self.ur_tts if form == "tts" else self.ur_display


@dataclass(frozen=True)
class EmergencyService:
    key: str
    name: NamedForms
    number: str


@dataclass(frozen=True)
class SafetyConfig:
    emergency_services: tuple[EmergencyService, ...]
    clinic_name: NamedForms
    clinic_phone: str
    deploy_profile: str = "dev"

    def service(self, key: str) -> EmergencyService:
        for s in self.emergency_services:
            if s.key == key:
                return s
        raise KeyError(key)

    @property
    def emergency_numbers(self) -> frozenset[str]:
        return frozenset(s.number for s in self.emergency_services)


DEFAULTS = {
    "emergency_services": [
        {
            "key": "rescue_1122",
            "name": {"en": "Rescue", "ur_display": "ریسکیو", "ur_tts": "रेस्क्यू"},
            "number": "1122",
        },
        {
            "key": "edhi_115",
            "name": {"en": "Edhi", "ur_display": "ایدھی", "ur_tts": "ईधी"},
            "number": "115",
        },
    ],
    "clinic_name": {"en": "Clinic", "ur_display": "کلینک", "ur_tts": "क्लिनिक"},
    "clinic_phone": "+920000000000",
}


def load_config(path: Path | None = None, deploy_profile: str | None = None) -> SafetyConfig:
    env_path = os.environ.get("CLINIC_SAFETY_CONFIG")
    data = DEFAULTS
    if path or env_path:
        data = yaml.safe_load(Path(path or env_path).read_text(encoding="utf-8"))  # type: ignore[arg-type]
    services = tuple(
        EmergencyService(s["key"], NamedForms(**s["name"]), str(s["number"]))
        for s in data["emergency_services"]
    )
    if len(services) < 1 or any(not s.number.isdigit() for s in services):
        raise ValueError("emergency_services must list at least one all-digit number")
    return SafetyConfig(
        emergency_services=services,
        clinic_name=NamedForms(**data["clinic_name"]),
        clinic_phone=str(data["clinic_phone"]),
        deploy_profile=deploy_profile
        or os.environ.get("CLINIC_DEPLOY_PROFILE", "dev").strip().lower(),
    )
