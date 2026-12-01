"""Scan the local Hugging Face cache and classify every model folder.

NETWORK: reads repo metadata from the Hugging Face API (``model_info`` with
``files_metadata=True``). It never downloads model files and never deletes anything.
Operator/provisioning tool only: services must never call this (ADR 0003).

For every ``models--*`` folder (and every manifest entry) it:
  * resolves the revision to check (manifest pin, else refs/main, else the only snapshot),
  * fetches that revision's file list with sizes and sha256 / git blob ids,
  * writes deploy/models/lock/<org>--<name>.json for manifest entries,
  * classifies the folder (complete / partial / metadata-only) against the entry's
    allow_patterns, and also reports how much of the full repo is present.

Usage:
    uv run python -m scripts.models.scan [--update-manifest] [--no-hash]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.models import registry as reg


@dataclass
class FolderReport:
    repo_id: str
    in_manifest: bool
    revision: str | None
    snapshots: list[str]
    note: str = ""
    subset: reg.ModelCheck | None = None
    full_present: int = 0
    full_total: int = 0
    full_bytes_present: int = 0
    full_bytes_total: int = 0


def _lfs_sha256(sibling: Any) -> str | None:
    lfs = getattr(sibling, "lfs", None)
    if lfs is None:
        return None
    return lfs.get("sha256") if isinstance(lfs, dict) else getattr(lfs, "sha256", None)


def remote_files(api: Any, repo_id: str, revision: str) -> list[reg.LockedFile]:
    info = api.model_info(repo_id, revision=revision, files_metadata=True)
    files = []
    for s in info.siblings:
        sha = _lfs_sha256(s)
        files.append(
            reg.LockedFile(
                path=s.rfilename,
                size=int(s.size or 0),
                sha256=sha,
                git_sha1=None if sha else s.blob_id,
            )
        )
    return files


def local_revision(folder: Path) -> str | None:
    ref = folder / "refs" / "main"
    if ref.is_file():
        return ref.read_text(encoding="utf-8").strip()
    snaps = sorted(p.name for p in (folder / "snapshots").glob("*")) if folder.is_dir() else []
    return snaps[0] if len(snaps) == 1 else None


def scan(
    api: Any,
    manifest: reg.Manifest,
    cache_dir: Path,
    lock_dir: Path,
    *,
    verify_hash: bool = True,
) -> list[FolderReport]:
    by_repo = manifest.by_repo()
    repo_ids = {reg.repo_id_from_folder(p.name) for p in cache_dir.glob("models--*")}
    repo_ids |= set(by_repo)
    reports = []
    for repo_id in sorted(repo_ids, key=str.lower):
        folder = cache_dir / reg.repo_folder_name(repo_id)
        entry = by_repo.get(repo_id)
        snapshots = sorted(p.name for p in (folder / "snapshots").glob("*"))
        revision = entry.revision if entry else local_revision(folder)
        report = FolderReport(repo_id, entry is not None, revision, snapshots)
        if revision is None:
            report.note = "no refs and no snapshot (empty folder)"
            reports.append(report)
            continue
        files = remote_files(api, repo_id, revision)
        if entry:
            reg.write_lock(reg.Lock(repo_id, revision, files), lock_dir)
            subset_files = reg.select_files(files, entry.allow_patterns)
            if not subset_files:
                report.note = "allow_patterns match no files in the repo"
        else:
            subset_files = files
        report.subset = reg.check_model(
            cache_dir, repo_id, revision, subset_files, verify_hash=verify_hash
        )
        snapshot = folder / "snapshots" / revision
        present = [f for f in files if (snapshot / f.path).is_file()]
        report.full_present, report.full_total = len(present), len(files)
        report.full_bytes_present = sum(f.size for f in present)
        report.full_bytes_total = sum(f.size for f in files)
        extra = [s for s in snapshots if s != revision]
        if extra:
            report.note = f"extra snapshot(s) kept: {', '.join(s[:12] for s in extra)}"
        reports.append(report)
    return reports


def format_report(reports: list[FolderReport]) -> str:
    lines = [
        f"{'repo':48} {'man':3} {'rev':12} {'status':13} {'files ok/exp':12} "
        f"{'size (subset)':>13} {'full repo present':>22}  notes",
    ]
    for r in reports:
        if r.subset is None:
            status, files, size, full = "metadata-only", "-", "-", "-"
        else:
            c = r.subset
            status = c.completeness
            n_exp = len(c.ok) + len(c.missing) + len(c.mismatched)
            files = f"{len(c.ok)}/{n_exp}"
            size = reg.human_bytes(c.expected_bytes)
            full = (
                f"{r.full_present}/{r.full_total} "
                f"({reg.human_bytes(r.full_bytes_present)}/{reg.human_bytes(r.full_bytes_total)})"
            )
        notes = [r.note] if r.note else []
        if r.subset is not None:
            if r.subset.mismatched:
                notes.append("MISMATCH: " + ", ".join(f.path for f in r.subset.mismatched))
            if r.subset.missing and r.subset.snapshot_present:
                shown = ", ".join(f.path for f in r.subset.missing[:4])
                more = len(r.subset.missing) - 4
                notes.append("missing: " + shown + (f" (+{more} more)" if more > 0 else ""))
            if r.subset.incomplete_blobs:
                notes.append(f"{r.subset.incomplete_blobs} .incomplete blob(s)")
            if r.subset.stale_incomplete_blobs:
                notes.append(
                    f"{r.subset.stale_incomplete_blobs} stale partial file(s), "
                    f"{reg.human_bytes(r.subset.stale_incomplete_bytes)}"
                )
            if not r.subset.snapshot_present:
                notes.append("refs only, no snapshot")
        lines.append(
            f"{r.repo_id:48} {'yes' if r.in_manifest else 'no':3} {(r.revision or '-')[:12]:12} "
            f"{status:13} {files:12} {size:>13} {full:>22}  {'; '.join(notes)}"
        )
    return "\n".join(lines)


def update_manifest(manifest: reg.Manifest, reports: list[FolderReport]) -> None:
    by_repo = {r.repo_id: r for r in reports}
    for entry in manifest.models:
        report = by_repo.get(entry.repo_id)
        if report is None or report.subset is None:
            continue
        entry.completeness = report.subset.completeness
        entry.size_bytes = report.subset.expected_bytes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--manifest", type=Path, default=reg.MANIFEST_PATH)
    parser.add_argument("--lock-dir", type=Path, default=reg.LOCK_DIR)
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument(
        "--update-manifest",
        action="store_true",
        help="write completeness and size_bytes back into the manifest",
    )
    parser.add_argument("--no-hash", action="store_true", help="check sizes only (fast, weaker)")
    args = parser.parse_args(argv)

    from huggingface_hub import HfApi  # imported lazily: tests never need it

    manifest = reg.load_manifest(args.manifest)
    cache_dir = args.cache_dir or reg.hub_cache_dir()
    reports = scan(HfApi(), manifest, cache_dir, args.lock_dir, verify_hash=not args.no_hash)
    print(f"HF cache: {cache_dir}")
    print(format_report(reports))
    if args.update_manifest:
        update_manifest(manifest, reports)
        reg.dump_manifest(manifest, args.manifest)
        print(f"\nmanifest updated: {args.manifest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
