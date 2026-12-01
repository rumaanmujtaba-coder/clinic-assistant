"""The committed manifest, lock files and generated licence register stay consistent."""

from __future__ import annotations

from scripts.models import licence_report
from scripts.models import registry as reg


def test_committed_manifest_is_valid_and_locked() -> None:
    manifest = reg.load_manifest()
    for entry in manifest.models:
        lock = reg.load_lock(entry.repo_id)
        assert lock.revision == entry.revision, entry.repo_id
        assert reg.select_files(lock.files, entry.allow_patterns), entry.repo_id


def test_non_commercial_models_are_rejected() -> None:
    for entry in reg.load_manifest().models:
        if entry.commercial_use == "no":
            assert entry.status == "rejected", entry.repo_id


def test_selected_models_pass_licence_policy() -> None:
    for entry in reg.load_manifest().models:
        if entry.status == "selected":
            assert reg.licence_decision(entry)[0], entry.repo_id


def test_licences_md_is_up_to_date() -> None:
    expected = licence_report.render(reg.load_manifest())
    assert licence_report.OUTPUT_PATH.read_text(encoding="utf-8") == expected


def test_report_has_models_and_libraries_sections() -> None:
    text = licence_report.render(reg.load_manifest())
    assert "## Models" in text and "## Libraries" in text
    assert "silero-vad" in text


def test_report_marks_unlicensed_candidate_blocked() -> None:
    from tests.models.conftest import entry_dict

    manifest = reg.parse_manifest(
        {
            "schema_version": 1,
            "models": [entry_dict("org/nolicence", licence="unknown", status="candidate")],
        }
    )
    assert "**BLOCKED**" in licence_report.render(manifest)


def test_lock_files_contain_only_checksums() -> None:
    """Lock files are excluded from detect-secrets, so they may hold nothing but checksums."""
    import json
    import re

    hex40, hex64 = re.compile(r"^[0-9a-f]{40}$"), re.compile(r"^[0-9a-f]{64}$")
    lock_files = sorted(reg.LOCK_DIR.glob("*.json"))
    assert lock_files
    for path in lock_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert set(data) == {"repo_id", "revision", "files"}, path.name
        assert re.fullmatch(r"[\w.-]+/[\w.-]+", data["repo_id"]), path.name
        assert hex40.match(data["revision"]), path.name
        for f in data["files"]:
            assert set(f) in ({"path", "size", "sha256"}, {"path", "size", "git_sha1"}), path.name
            assert isinstance(f["size"], int) and f["size"] >= 0, path.name
            assert ".." not in f["path"].split("/") and not f["path"].startswith("/"), path.name
            assert hex64.match(f["sha256"]) if "sha256" in f else hex40.match(f["git_sha1"]), (
                f"{path.name}: {f['path']}"
            )
