"""Owner item A-5 (2026-12-23): the clinic phone patients are told to call comes from the
environment (CLINIC_PHONE in deploy/.env), not the synthetic placeholder. Only a well-formed
phone number is used; anything else leaves the placeholder, which the admin Service health page
flags. The slot is still minted from configuration and the templates still go through the gate.
Synthetic numbers only (rule 6)."""

from __future__ import annotations

import pytest

from services.admin import health
from services.safety.config import PLACEHOLDER_CLINIC_PHONE, load_config, normalise_phone
from services.safety.gate import OutboundMessage, SessionContext
from services.safety.provenance import config_slot

CONFIGURED = "+92 42 3500-0001"  # synthetic
NORMALISED = "+924235000001"


@pytest.fixture
def phone_env(monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setenv("CLINIC_PHONE", CONFIGURED)


def test_unset_keeps_the_placeholder(monkeypatch) -> None:
    monkeypatch.delenv("CLINIC_PHONE", raising=False)
    cfg = load_config()
    assert cfg.clinic_phone == PLACEHOLDER_CLINIC_PHONE and cfg.clinic_phone_is_placeholder


def test_env_value_is_normalised_and_used(phone_env) -> None:
    cfg = load_config()
    assert cfg.clinic_phone == NORMALISED and not cfg.clinic_phone_is_placeholder
    assert config_slot(cfg, "clinic_phone").value == NORMALISED


@pytest.mark.parametrize(
    "bad", ["", "call reception", "12345", "+92 42 {clinic}", "+9242350000011112222", "0300-ABC"]
)
def test_invalid_values_fall_back_to_the_placeholder(monkeypatch, bad) -> None:
    monkeypatch.setenv("CLINIC_PHONE", bad)
    assert normalise_phone(bad) is None
    assert load_config().clinic_phone == PLACEHOLDER_CLINIC_PHONE


def test_env_overrides_the_yaml_file(monkeypatch, tmp_path, phone_env) -> None:
    import yaml

    from services.safety.config import DEFAULTS

    p = tmp_path / "safety.yaml"
    p.write_text(yaml.safe_dump({**DEFAULTS, "clinic_phone": "+920000000099"}), encoding="utf-8")
    monkeypatch.setenv("CLINIC_SAFETY_CONFIG", str(p))
    assert load_config().clinic_phone == NORMALISED
    monkeypatch.delenv("CLINIC_PHONE")
    assert load_config().clinic_phone == "+920000000099"


@pytest.mark.parametrize("language", ["en", "ur"])
def test_templates_render_the_configured_number_through_the_gate(phone_env, kit, language) -> None:
    """`kit` loads its configuration after `phone_env` set CLINIC_PHONE."""
    assert kit.config.clinic_phone == NORMALISED
    d = kit.sender.send(
        OutboundMessage(
            channel="chat",
            language=language,
            template_key="identity.locked",
            slots={"clinic_phone": config_slot(kit.config, "clinic_phone")},
            session=SessionContext("sess-a5"),
            recipient="sess-a5",
        )
    )
    assert d.allowed, d.reason_code
    sent = kit.sent("chat")[-1]
    assert NORMALISED in sent and PLACEHOLDER_CLINIC_PHONE not in sent


def test_admin_health_warns_only_while_the_placeholder_is_configured(monkeypatch) -> None:
    monkeypatch.delenv("CLINIC_PHONE", raising=False)
    assert health.config_warnings() == [
        {"code": "clinic_phone_placeholder", "setting": "CLINIC_PHONE"}
    ]
    monkeypatch.setenv("CLINIC_PHONE", CONFIGURED)
    assert health.config_warnings() == []

    def boom():  # noqa: ANN202
        raise OSError("unreadable")

    assert health.config_warnings(boom)[0]["code"] == "safety_config_unreadable"
