"""Model registry: manifest schema, licence policy, lock files, cache integrity checks.

Shared by ``scan.py``, ``fetch.py`` and ``licence_report.py``. Nothing in this module touches
the network. See docs/adr/0003-offline-models.md.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = REPO_ROOT / "deploy" / "models" / "manifest.yaml"
LOCK_DIR = REPO_ROOT / "deploy" / "models" / "lock"

SLOTS = frozenset(
    {
        "llm",
        "asr",
        "tts",
        "vad",
        "turn_detection",
        "embed",
        "rerank",
        "guard",
        "diarization",
        "ocr_vlm",
        "speaker_verification",
    }
)
STATUSES = frozenset({"candidate", "selected", "rejected"})
DOWNLOAD_MODES = frozenset({"auto", "hold"})
COMMERCIAL_USE = frozenset({"yes", "no", "unknown"})
COMPLETENESS = frozenset({"complete", "partial", "metadata-only"})

# Licences usable without an override (CLAUDE.md rule 5, ADR 0003). Glob patterns, lower-case.
LICENCE_ALLOWLIST: tuple[str, ...] = ("apache-2.0", "mit", "bsd-*", "cc-by-4.0")
MIN_JUSTIFICATION_CHARS = 20

# Files with these suffixes count as model weights when classifying a cache folder.
WEIGHT_SUFFIXES: tuple[str, ...] = (
    ".safetensors",
    ".bin",
    ".pt",
    ".pth",
    ".onnx",
    ".onnx_data",
    ".gguf",
    ".ckpt",
    ".msgpack",
    ".h5",
    ".npz",
)

_REVISION_RE = re.compile(r"^[0-9a-f]{40}$")
_HASH_CHUNK = 8 * 1024 * 1024


class ManifestError(ValueError):
    """The manifest is malformed or violates the licence policy schema."""


# --------------------------------------------------------------------------------------
# Manifest
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LicenceOverride:
    licence: str
    justification: str


@dataclass
class ModelEntry:
    slot: str
    repo_id: str
    revision: str
    licence: str
    commercial_use: str
    status: str
    download: str
    completeness: str
    size_bytes: int
    allow_patterns: list[str]
    notes: str = ""
    licence_override: LicenceOverride | None = None

    @property
    def folder_name(self) -> str:
        return repo_folder_name(self.repo_id)


@dataclass
class Library:
    name: str
    licence: str
    source: str
    notes: str = ""


@dataclass
class Manifest:
    models: list[ModelEntry]
    libraries: list[Library] = field(default_factory=list)
    schema_version: int = 1

    def by_repo(self) -> dict[str, ModelEntry]:
        return {m.repo_id: m for m in self.models}


def repo_folder_name(repo_id: str) -> str:
    return "models--" + repo_id.replace("/", "--")


def repo_id_from_folder(folder_name: str) -> str:
    return folder_name.removeprefix("models--").replace("--", "/", 1)


def _require(raw: dict[str, Any], key: str, where: str) -> Any:
    if key not in raw or raw[key] is None or raw[key] == "":
        raise ManifestError(f"{where}: missing required field '{key}'")
    return raw[key]


def _one_of(value: str, allowed: frozenset[str], key: str, where: str) -> str:
    if value not in allowed:
        raise ManifestError(f"{where}: {key}={value!r} not in {sorted(allowed)}")
    return value


def parse_override(raw: Any, licence: str, where: str) -> LicenceOverride | None:
    """Validate a ``licence_override`` block. A written justification is mandatory."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ManifestError(f"{where}: licence_override must be a mapping")
    o_licence = str(raw.get("licence") or "").strip().lower()
    justification = str(raw.get("justification") or "").strip()
    if o_licence != licence:
        raise ManifestError(
            f"{where}: licence_override.licence ({o_licence!r}) must match the entry's licence "
            f"({licence!r})"
        )
    if len(justification) < MIN_JUSTIFICATION_CHARS:
        raise ManifestError(
            f"{where}: licence_override needs a written justification "
            f"(at least {MIN_JUSTIFICATION_CHARS} characters)"
        )
    return LicenceOverride(licence=o_licence, justification=justification)


def parse_entry(raw: dict[str, Any], index: int) -> ModelEntry:
    if not isinstance(raw, dict):
        raise ManifestError(f"models[{index}]: entry must be a mapping")
    where = f"models[{index}] ({raw.get('repo_id', '?')})"
    repo_id = str(_require(raw, "repo_id", where))
    if repo_id.count("/") != 1:
        raise ManifestError(f"{where}: repo_id must look like 'org/name'")
    revision = str(_require(raw, "revision", where))
    if not _REVISION_RE.match(revision):
        raise ManifestError(f"{where}: revision must be a full 40-character commit hash")
    licence = str(_require(raw, "licence", where)).strip().lower()
    patterns = _require(raw, "allow_patterns", where)
    if not isinstance(patterns, list) or not all(isinstance(p, str) and p for p in patterns):
        raise ManifestError(f"{where}: allow_patterns must be a non-empty list of strings")
    size = raw.get("size_bytes", 0)
    if not isinstance(size, int) or size < 0:
        raise ManifestError(f"{where}: size_bytes must be a non-negative integer")
    return ModelEntry(
        slot=_one_of(str(_require(raw, "slot", where)), SLOTS, "slot", where),
        repo_id=repo_id,
        revision=revision,
        licence=licence,
        commercial_use=_one_of(
            str(_require(raw, "commercial_use", where)), COMMERCIAL_USE, "commercial_use", where
        ),
        status=_one_of(str(_require(raw, "status", where)), STATUSES, "status", where),
        download=_one_of(str(raw.get("download", "auto")), DOWNLOAD_MODES, "download", where),
        completeness=_one_of(
            str(_require(raw, "completeness", where)), COMPLETENESS, "completeness", where
        ),
        size_bytes=size,
        allow_patterns=list(patterns),
        notes=str(raw.get("notes") or "").strip(),
        licence_override=parse_override(raw.get("licence_override"), licence, where),
    )


def parse_manifest(data: Any) -> Manifest:
    if not isinstance(data, dict):
        raise ManifestError("manifest must be a mapping")
    if data.get("schema_version") != 1:
        raise ManifestError("manifest schema_version must be 1")
    raw_models = data.get("models")
    if not isinstance(raw_models, list) or not raw_models:
        raise ManifestError("manifest must contain a non-empty 'models' list")
    models = [parse_entry(raw, i) for i, raw in enumerate(raw_models)]
    seen: set[str] = set()
    for m in models:
        if m.repo_id in seen:
            raise ManifestError(f"duplicate repo_id {m.repo_id}")
        seen.add(m.repo_id)
    libraries = []
    for i, raw in enumerate(data.get("libraries") or []):
        where = f"libraries[{i}]"
        libraries.append(
            Library(
                name=str(_require(raw, "name", where)),
                licence=str(_require(raw, "licence", where)).strip().lower(),
                source=str(_require(raw, "source", where)),
                notes=str(raw.get("notes") or "").strip(),
            )
        )
    return Manifest(models=models, libraries=libraries)


def load_manifest(path: Path = MANIFEST_PATH) -> Manifest:
    with path.open(encoding="utf-8") as fh:
        return parse_manifest(yaml.safe_load(fh))


MANIFEST_HEADER = """\
# Model registry (CLAUDE.md rule 5, ADR 0003).
# Curated by hand; `completeness` and `size_bytes` are refreshed by
#   uv run python -m scripts.models.scan --update-manifest
# Expected per-file hashes live in deploy/models/lock/. docs/licences.md is generated from
# this file by scripts/models/licence_report.py: do not edit it by hand.
"""


def dump_manifest(manifest: Manifest, path: Path = MANIFEST_PATH) -> None:
    def entry_dict(m: ModelEntry) -> dict[str, Any]:
        d = asdict(m)
        if m.licence_override is None:
            d.pop("licence_override")
        return d

    data = {
        "schema_version": manifest.schema_version,
        "models": [entry_dict(m) for m in manifest.models],
        "libraries": [asdict(lib) for lib in manifest.libraries],
    }
    body = yaml.safe_dump(data, sort_keys=False, width=100, allow_unicode=True)
    path.write_text(MANIFEST_HEADER + body, encoding="utf-8")


# --------------------------------------------------------------------------------------
# Licence policy
# --------------------------------------------------------------------------------------


def licence_allowlisted(licence: str) -> bool:
    lic = licence.strip().lower()
    return any(fnmatch.fnmatchcase(lic, pattern) for pattern in LICENCE_ALLOWLIST)


def licence_decision(entry: ModelEntry) -> tuple[bool, str]:
    """Return (allowed, reason). Rejected entries are never allowed."""
    if entry.status == "rejected":
        return False, "status is rejected"
    if licence_allowlisted(entry.licence):
        return True, f"allowlisted ({entry.licence})"
    if entry.licence_override is not None:
        return True, f"override: {entry.licence_override.justification}"
    return False, (
        f"licence {entry.licence!r} is not on the allowlist {list(LICENCE_ALLOWLIST)} and "
        "has no licence_override"
    )


# --------------------------------------------------------------------------------------
# Lock files (expected hashes for the pinned revision)
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class LockedFile:
    path: str
    size: int
    sha256: str | None = None  # LFS files
    git_sha1: str | None = None  # non-LFS files (the Hub only exposes the git blob id)

    def __post_init__(self) -> None:
        if (self.sha256 is None) == (self.git_sha1 is None):
            raise ValueError(f"{self.path}: exactly one of sha256 / git_sha1 is required")


@dataclass
class Lock:
    repo_id: str
    revision: str
    files: list[LockedFile]


def lock_path(repo_id: str, lock_dir: Path = LOCK_DIR) -> Path:
    return lock_dir / (repo_id.replace("/", "--") + ".json")


def write_lock(lock: Lock, lock_dir: Path = LOCK_DIR) -> Path:
    lock_dir.mkdir(parents=True, exist_ok=True)
    path = lock_path(lock.repo_id, lock_dir)
    files = [
        {k: v for k, v in asdict(f).items() if v is not None}
        for f in sorted(lock.files, key=lambda f: f.path)
    ]
    payload = {"repo_id": lock.repo_id, "revision": lock.revision, "files": files}
    path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    return path


def load_lock(repo_id: str, lock_dir: Path = LOCK_DIR) -> Lock:
    data = json.loads(lock_path(repo_id, lock_dir).read_text(encoding="utf-8"))
    return Lock(
        repo_id=data["repo_id"],
        revision=data["revision"],
        files=[LockedFile(**f) for f in data["files"]],
    )


def select_files(files: list[LockedFile], allow_patterns: list[str]) -> list[LockedFile]:
    """Files matching any allow pattern (fnmatch, same semantics as huggingface_hub)."""
    return [f for f in files if any(fnmatch.fnmatchcase(f.path, p) for p in allow_patterns)]


# --------------------------------------------------------------------------------------
# Hashing
# --------------------------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(_HASH_CHUNK):
            h.update(chunk)
    return h.hexdigest()


def git_blob_sha1(path: Path) -> str:
    """Git blob id: sha1(b"blob <size>\\0" + content). Integrity check, not a security hash."""
    h = hashlib.sha1(usedforsecurity=False)
    h.update(f"blob {path.stat().st_size}\0".encode())
    with path.open("rb") as fh:
        while chunk := fh.read(_HASH_CHUNK):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------------------
# Cache inspection
# --------------------------------------------------------------------------------------


def hub_cache_dir() -> Path:
    if value := os.environ.get("HF_HUB_CACHE"):
        return Path(value)
    if value := os.environ.get("HF_HOME"):
        return Path(value) / "hub"
    return Path.home() / ".cache" / "huggingface" / "hub"


def is_weight_file(path: str) -> bool:
    return path.endswith(WEIGHT_SUFFIXES)


FILE_OK, FILE_MISSING, FILE_MISMATCH = "ok", "missing", "mismatch"


def check_file(snapshot_dir: Path, locked: LockedFile, *, verify_hash: bool = True) -> str:
    path = snapshot_dir / locked.path
    if not path.is_file():  # follows symlinks; a dangling link counts as missing
        return FILE_MISSING
    if path.stat().st_size != locked.size:
        return FILE_MISMATCH
    if not verify_hash:
        return FILE_OK
    actual = sha256_file(path) if locked.sha256 else git_blob_sha1(path)
    return FILE_OK if actual == (locked.sha256 or locked.git_sha1) else FILE_MISMATCH


@dataclass
class ModelCheck:
    repo_id: str
    revision: str
    completeness: str
    ok: list[LockedFile] = field(default_factory=list)
    missing: list[LockedFile] = field(default_factory=list)
    mismatched: list[LockedFile] = field(default_factory=list)
    incomplete_blobs: int = 0  # partial downloads whose blob is not (yet) present
    stale_incomplete_blobs: int = 0  # leftovers of interrupted downloads; blob already present
    stale_incomplete_bytes: int = 0
    snapshot_present: bool = False

    @property
    def expected_bytes(self) -> int:
        return sum(f.size for f in self.ok + self.missing + self.mismatched)

    @property
    def missing_bytes(self) -> int:
        return sum(f.size for f in self.missing)

    @property
    def healthy(self) -> bool:
        return self.completeness == "complete"


def incomplete_blobs(cache_dir: Path, repo_id: str) -> tuple[list[Path], list[Path]]:
    """Split ``*.incomplete`` files into (active, stale).

    huggingface_hub names a partial download after the blob it is building
    (``<etag>.incomplete`` or ``<etag>.<suffix>.incomplete``). If that blob already exists, the
    partial file is a stale leftover of an interrupted attempt, not a download in flight.
    Nothing is deleted here: the cache is never modified by this module.
    """
    blobs = cache_dir / repo_folder_name(repo_id) / "blobs"
    if not blobs.is_dir():
        return [], []
    active, stale = [], []
    for p in sorted(blobs.glob("*.incomplete")):
        target = blobs / p.name.split(".", 1)[0]
        (stale if target.is_file() else active).append(p)
    return active, stale


def count_incomplete_blobs(cache_dir: Path, repo_id: str) -> int:
    return len(incomplete_blobs(cache_dir, repo_id)[0])


def check_model(
    cache_dir: Path,
    repo_id: str,
    revision: str,
    files: list[LockedFile],
    *,
    verify_hash: bool = True,
) -> ModelCheck:
    """Compare the cached snapshot of ``revision`` with the expected ``files``.

    complete      every expected file present with the right size (and hash), and no download
                  in flight (stale leftovers of interrupted downloads are reported, not counted)
    metadata-only no snapshot, or no expected weight file present at all
    partial       anything in between (missing / mismatched files, or a download in flight)
    """
    snapshot = cache_dir / repo_folder_name(repo_id) / "snapshots" / revision
    result = ModelCheck(repo_id=repo_id, revision=revision, completeness="metadata-only")
    active, stale = incomplete_blobs(cache_dir, repo_id)
    result.incomplete_blobs = len(active)
    result.stale_incomplete_blobs = len(stale)
    result.stale_incomplete_bytes = sum(p.stat().st_size for p in stale)
    result.snapshot_present = snapshot.is_dir()
    for f in files:
        status = (
            check_file(snapshot, f, verify_hash=verify_hash)
            if result.snapshot_present
            else FILE_MISSING
        )
        {FILE_OK: result.ok, FILE_MISSING: result.missing, FILE_MISMATCH: result.mismatched}[
            status
        ].append(f)

    present = result.ok + result.mismatched
    expects_weights = any(is_weight_file(f.path) for f in files)
    has_weights = any(is_weight_file(f.path) for f in present)
    if result.snapshot_present and not result.missing and not result.mismatched:
        result.completeness = "complete" if result.incomplete_blobs == 0 else "partial"
    elif not result.snapshot_present or (expects_weights and not has_weights):
        result.completeness = "partial" if result.incomplete_blobs else "metadata-only"
    else:
        result.completeness = "partial"
    return result


def human_bytes(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1000 or unit == "TB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1000
    raise AssertionError("unreachable")
