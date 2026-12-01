"""Licence allowlist and override rules (CLAUDE.md rule 5)."""

from __future__ import annotations

import pytest

from scripts.models import fetch
from scripts.models import registry as reg
from tests.models.conftest import CONFIG, WEIGHTS, entry_dict


@pytest.mark.parametrize(
    "licence", ["apache-2.0", "MIT", "bsd-2-clause", "bsd-3-clause", "cc-by-4.0"]
)
def test_allowlisted_licences_pass(licence: str) -> None:
    assert reg.licence_allowlisted(licence)


@pytest.mark.parametrize(
    "licence", ["cc-by-nc-4.0", "unknown", "llama3", "gpl-3.0", "other", "cc-by-sa-4.0", ""]
)
def test_non_allowlisted_licences_rejected(licence: str) -> None:
    assert not reg.licence_allowlisted(licence)
    entry = reg.parse_entry(entry_dict("org/m", licence=licence or "none"), 0)
    allowed, reason = reg.licence_decision(entry)
    assert not allowed
    assert "allowlist" in reason


def test_rejected_status_is_never_allowed() -> None:
    entry = reg.parse_entry(entry_dict("org/m", status="rejected"), 0)
    assert reg.licence_decision(entry) == (False, "status is rejected")


@pytest.mark.parametrize(
    "override",
    [
        {"licence": "llama3"},
        {"licence": "llama3", "justification": ""},
        {"licence": "llama3", "justification": "   "},
        {"licence": "llama3", "justification": "ok by me"},
        {"licence": "other-licence", "justification": "A long enough written justification."},
        "yes",
    ],
)
def test_override_requires_matching_licence_and_written_justification(override: object) -> None:
    raw = entry_dict("org/m", licence="llama3", licence_override=override)
    with pytest.raises(reg.ManifestError):
        reg.parse_entry(raw, 0)


def test_override_with_justification_allows() -> None:
    why = "Legal reviewed the licence on 2026-12-01; commercial use permitted for <700M MAU."
    raw = entry_dict(
        "org/m", licence="llama3", licence_override={"licence": "llama3", "justification": why}
    )
    entry = reg.parse_entry(raw, 0)
    allowed, reason = reg.licence_decision(entry)
    assert allowed
    assert why in reason


def test_fetch_blocks_non_allowlisted_model_without_downloading(
    hub, write_manifest, monkeypatch, capsys
) -> None:
    hub.make_repo("org/nc", {"config.json": CONFIG, "model.safetensors": WEIGHTS}, present=set())
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(fetch, "DOWNLOADER", lambda **kw: calls.append(kw))
    manifest = write_manifest(entry_dict("org/nc", licence="cc-by-nc-4.0", commercial_use="no"))
    code = fetch.main(
        [
            "--manifest",
            str(manifest),
            "--lock-dir",
            str(hub.lock_dir),
            "--cache-dir",
            str(hub.cache),
        ]
    )
    assert code == 1
    assert calls == []
    assert "BLOCKED" in capsys.readouterr().out
