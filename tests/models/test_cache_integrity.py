"""Cache classification, checksum verification, idempotent fetch, bundle guard."""

from __future__ import annotations

import tarfile
from pathlib import Path

from scripts.models import fetch
from scripts.models import registry as reg
from tests.models.conftest import CONFIG, REV, WEIGHTS, entry_dict

FILES = {"config.json": CONFIG, "model.safetensors": WEIGHTS}


def _args(hub, manifest: Path, *extra: str) -> list[str]:
    return [
        "--manifest",
        str(manifest),
        "--lock-dir",
        str(hub.lock_dir),
        "--cache-dir",
        str(hub.cache),
        *extra,
    ]


# ---- classification -----------------------------------------------------------------------


def test_complete_folder(hub) -> None:
    locked = hub.make_repo("org/full", FILES)
    assert reg.check_model(hub.cache, "org/full", REV, locked).completeness == "complete"


def test_missing_file_is_partial(hub) -> None:
    files = {**FILES, "model-2.safetensors": WEIGHTS + b"2"}
    locked = hub.make_repo("org/part", files, present={"config.json", "model.safetensors"})
    check = reg.check_model(hub.cache, "org/part", REV, locked)
    assert check.completeness == "partial"
    assert [f.path for f in check.missing] == ["model-2.safetensors"]


def test_incomplete_blob_is_partial(hub) -> None:
    locked = hub.make_repo("org/inflight", FILES, incomplete=1)
    check = reg.check_model(hub.cache, "org/inflight", REV, locked)
    assert check.completeness == "partial"
    assert check.incomplete_blobs == 1


def test_stale_incomplete_blob_does_not_block_complete(hub) -> None:
    locked = hub.make_repo("org/stale", FILES)
    blobs = hub.cache / reg.repo_folder_name("org/stale") / "blobs"
    existing = next(p for p in blobs.iterdir() if not p.name.endswith(".incomplete"))
    leftover = blobs / f"{existing.name}.d9654664.incomplete"
    leftover.write_bytes(b"partial")
    check = reg.check_model(hub.cache, "org/stale", REV, locked)
    assert check.completeness == "complete"
    assert (check.incomplete_blobs, check.stale_incomplete_blobs) == (0, 1)
    assert leftover.exists()  # never deleted


def test_config_only_snapshot_is_metadata_only(hub) -> None:
    locked = hub.make_repo("org/meta", FILES, present={"config.json"})
    assert reg.check_model(hub.cache, "org/meta", REV, locked).completeness == "metadata-only"


def test_refs_only_folder_is_metadata_only(hub) -> None:
    locked = hub.make_repo("org/refs", FILES, present=set())
    check = reg.check_model(hub.cache, "org/refs", REV, locked)
    assert check.completeness == "metadata-only"
    assert not check.snapshot_present


def test_dangling_symlink_counts_as_missing(hub) -> None:
    locked = hub.make_repo("org/dangling", FILES)
    folder = hub.cache / reg.repo_folder_name("org/dangling")
    blob = (folder / "snapshots" / REV / "model.safetensors").resolve()
    blob.unlink()
    check = reg.check_model(hub.cache, "org/dangling", REV, locked)
    assert [f.path for f in check.missing] == ["model.safetensors"]


# ---- checksum mismatch ---------------------------------------------------------------------


def _corrupt(hub, repo_id: str, path: str) -> None:
    target = (hub.cache / reg.repo_folder_name(repo_id) / "snapshots" / REV / path).resolve()
    data = bytearray(target.read_bytes())
    data[0] ^= 0xFF  # same size, different content
    target.write_bytes(bytes(data))


def test_lfs_checksum_mismatch_detected(hub, write_manifest, capsys) -> None:
    hub.make_repo("org/bad", FILES)
    _corrupt(hub, "org/bad", "model.safetensors")
    code = fetch.main(_args(hub, write_manifest(entry_dict("org/bad")), "--verify-only"))
    out = capsys.readouterr().out
    assert code == 1
    assert "MISMATCH" in out and "model.safetensors" in out


def test_non_lfs_git_sha1_mismatch_detected(hub) -> None:
    locked = hub.make_repo("org/badcfg", FILES)
    _corrupt(hub, "org/badcfg", "config.json")
    check = reg.check_model(hub.cache, "org/badcfg", REV, locked)
    assert [f.path for f in check.mismatched] == ["config.json"]


def test_verify_ok_and_candidate_failures_do_not_fail_exit(hub, write_manifest, capsys) -> None:
    hub.make_repo("org/good", FILES)
    hub.make_repo("org/cand", FILES, present={"config.json"})
    manifest = write_manifest(entry_dict("org/good"), entry_dict("org/cand", status="candidate"))
    assert fetch.main(_args(hub, manifest, "--verify-only", "--include-candidates")) == 0
    out = capsys.readouterr().out
    assert "org/good" in out and "OK" in out
    assert "org/cand" in out and "MISSING" in out


def test_fetch_refuses_to_overwrite_mismatched_file(hub, write_manifest, monkeypatch) -> None:
    hub.make_repo("org/bad2", FILES)
    _corrupt(hub, "org/bad2", "model.safetensors")
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(fetch, "DOWNLOADER", lambda **kw: calls.append(kw))
    assert fetch.main(_args(hub, write_manifest(entry_dict("org/bad2")))) == 1
    assert calls == []


# ---- idempotent fetch ----------------------------------------------------------------------


def test_fetch_is_idempotent(hub, write_manifest, monkeypatch) -> None:
    hub.make_repo("org/m", FILES, present={"config.json"})
    calls: list[dict[str, object]] = []

    def fake_download(**kw: object) -> str:
        calls.append(kw)
        hub.place(
            str(kw["repo_id"]), str(kw["filename"]), FILES[str(kw["filename"])], str(kw["revision"])
        )
        return ""

    monkeypatch.setattr(fetch, "DOWNLOADER", fake_download)
    manifest = write_manifest(entry_dict("org/m"))
    assert fetch.main(_args(hub, manifest)) == 0
    assert [c["filename"] for c in calls] == ["model.safetensors"]
    assert calls[0]["revision"] == REV
    before = sorted(p.name for p in hub.cache.rglob("*"))
    assert fetch.main(_args(hub, manifest)) == 0
    assert len(calls) == 1  # second run: no download, no network
    assert sorted(p.name for p in hub.cache.rglob("*")) == before


def test_hold_and_rejected_entries_never_downloaded(hub, write_manifest, monkeypatch) -> None:
    hub.make_repo("org/hold", FILES, present=set())
    hub.make_repo("org/rej", FILES, present=set())
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(fetch, "DOWNLOADER", lambda **kw: calls.append(kw))
    manifest = write_manifest(
        entry_dict("org/hold", download="hold"), entry_dict("org/rej", status="rejected")
    )
    assert fetch.main(_args(hub, manifest, "--include-candidates")) == 0
    assert calls == []


def test_large_download_refused_without_allow_large(
    hub, write_manifest, monkeypatch, capsys
) -> None:
    hub.make_repo("org/big", FILES, present={"config.json"})
    lock = reg.load_lock("org/big", hub.lock_dir)
    lock.files = [
        reg.LockedFile(f.path, 2_000_000_000, sha256=f.sha256)
        if f.path == "model.safetensors"
        else f
        for f in lock.files
    ]
    reg.write_lock(lock, hub.lock_dir)
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(fetch, "DOWNLOADER", lambda **kw: calls.append(kw))
    assert fetch.main(_args(hub, write_manifest(entry_dict("org/big")))) == 1
    assert calls == []
    assert "REFUSED" in capsys.readouterr().out


def test_dry_run_downloads_nothing(hub, write_manifest, monkeypatch, capsys) -> None:
    hub.make_repo("org/dry", FILES, present={"config.json"})
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(fetch, "DOWNLOADER", lambda **kw: calls.append(kw))
    assert fetch.main(_args(hub, write_manifest(entry_dict("org/dry")), "--dry-run")) == 0
    assert calls == []
    assert "WOULD" in capsys.readouterr().out


# ---- bundle --------------------------------------------------------------------------------


def test_bundle_refuses_path_inside_repo(hub, write_manifest) -> None:
    hub.make_repo("org/b", FILES)
    target = reg.REPO_ROOT / "deploy" / "bundle.tar"
    assert fetch.main(_args(hub, write_manifest(entry_dict("org/b")), "--bundle", str(target))) == 1
    assert not target.exists()


def test_bundle_contains_models_and_checksums(hub, write_manifest, tmp_path) -> None:
    hub.make_repo("org/b", FILES)
    out = tmp_path / "out" / "models.tar"
    assert fetch.main(_args(hub, write_manifest(entry_dict("org/b")), "--bundle", str(out))) == 0
    with tarfile.open(out) as tar:
        names = tar.getnames()
        sums = tar.extractfile("SHA256SUMS").read().decode()
    assert "manifest.yaml" in names
    assert f"models--org--b/snapshots/{REV}/model.safetensors" in names
    assert "models--org--b/refs/main" in names
    assert any(n.startswith("models--org--b/blobs/") for n in names)
    assert f"models--org--b/snapshots/{REV}/config.json" in sums
