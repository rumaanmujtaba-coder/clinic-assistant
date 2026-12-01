"""Fixtures for model-registry tests. No network: every socket connect fails."""

from __future__ import annotations

import hashlib
import socket
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml

from scripts.models import registry as reg

REV = "a" * 40


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: object, **_kwargs: object) -> None:
        raise RuntimeError("network access attempted in an offline test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def locked_for(path: str, content: bytes, *, lfs: bool) -> reg.LockedFile:
    if lfs:
        return reg.LockedFile(path, len(content), sha256=hashlib.sha256(content).hexdigest())
    blob = hashlib.sha1(f"blob {len(content)}\0".encode() + content, usedforsecurity=False)
    return reg.LockedFile(path, len(content), git_sha1=blob.hexdigest())


class FakeHub:
    """Builds HF-hub-layout repos (blobs + snapshot symlinks + refs) under a temp dir."""

    def __init__(self, root: Path) -> None:
        self.cache = root / "hub"
        self.lock_dir = root / "lock"
        self.cache.mkdir()

    def place(self, repo_id: str, path: str, content: bytes, revision: str = REV) -> None:
        folder = self.cache / reg.repo_folder_name(repo_id)
        blob = folder / "blobs" / hashlib.sha256(content).hexdigest()
        blob.parent.mkdir(parents=True, exist_ok=True)
        blob.write_bytes(content)
        link = folder / "snapshots" / revision / path
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(blob)
        (folder / "refs").mkdir(exist_ok=True)
        (folder / "refs" / "main").write_text(revision)

    def make_repo(
        self,
        repo_id: str,
        files: dict[str, bytes],
        *,
        present: set[str] | None = None,
        incomplete: int = 0,
        revision: str = REV,
    ) -> list[reg.LockedFile]:
        """Create a repo whose lock lists ``files``; only ``present`` ones are in the cache."""
        locked = [locked_for(p, c, lfs=reg.is_weight_file(p)) for p, c in files.items()]
        reg.write_lock(reg.Lock(repo_id, revision, locked), self.lock_dir)
        folder = self.cache / reg.repo_folder_name(repo_id)
        (folder / "refs").mkdir(parents=True, exist_ok=True)
        (folder / "refs" / "main").write_text(revision)
        for path, content in files.items():
            if present is None or path in present:
                self.place(repo_id, path, content, revision)
        for i in range(incomplete):
            (folder / "blobs").mkdir(parents=True, exist_ok=True)
            (folder / "blobs" / f"{i:064x}.incomplete").write_bytes(b"x")
        return locked


@pytest.fixture
def hub(tmp_path: Path) -> FakeHub:
    return FakeHub(tmp_path)


def entry_dict(repo_id: str, **overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "slot": "llm",
        "repo_id": repo_id,
        "revision": REV,
        "licence": "apache-2.0",
        "commercial_use": "yes",
        "status": "selected",
        "download": "auto",
        "completeness": "complete",
        "size_bytes": 0,
        "allow_patterns": ["*.json", "*.safetensors"],
        "notes": "",
    }
    base.update(overrides)
    return base


@pytest.fixture
def write_manifest(tmp_path: Path) -> Callable[..., Path]:
    def _write(*entries: dict[str, object]) -> Path:
        path = tmp_path / "manifest.yaml"
        path.write_text(yaml.safe_dump({"schema_version": 1, "models": list(entries)}))
        return path

    return _write


WEIGHTS = b"\x00\x01fake-weights" * 64
CONFIG = b'{"model_type": "fake"}'
