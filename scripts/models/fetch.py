"""Complete, verify and bundle the models pinned in deploy/models/manifest.yaml.

Modes (default scope: status == selected; add --include-candidates for candidates too):

  (default)        Complete pinned revisions into the HF cache: download only files that match
                   the entry's allow_patterns and are missing. Idempotent: when everything is
                   present and verified it makes no network call at all. NETWORK (Hub download).
  --dry-run        Show what the default mode would download; download nothing.
  --verify-only    Offline (HF_HUB_OFFLINE=1). Hash every expected file against the lock file
                   and report OK / MISSING / MISMATCH. Exit 1 if any *selected* model fails.
  --bundle PATH    Offline. Write a tar of the selected models (HF hub layout) plus SHA256SUMS,
                   the manifest and lock files, for cold deploys. PATH must be outside the repo
                   (the bundle lives on separate storage).

Policy (CLAUDE.md rule 5, ADR 0003):
  * licence must be on the allowlist or carry a licence_override with written justification;
  * rejected entries and entries with ``download: hold`` are never downloaded;
  * nothing in the cache is ever deleted or overwritten; mismatched files are reported, not
    replaced;
  * a model needing more than 1 GB of downloads is refused unless --allow-large is given
    (the project owner must approve large downloads).
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import tarfile
from pathlib import Path
from typing import Any

from scripts.models import registry as reg

LARGE_DOWNLOAD_BYTES = 1_000_000_000  # 1 GB


def _hf_download(**kwargs: Any) -> str:
    from huggingface_hub import hf_hub_download  # lazy: never imported in offline modes

    return hf_hub_download(**kwargs)


# Indirection so tests can substitute a fake downloader.
DOWNLOADER = _hf_download


def in_scope(entry: reg.ModelEntry, include_candidates: bool) -> bool:
    return entry.status == "selected" or (include_candidates and entry.status == "candidate")


def _load_lock_files(entry: reg.ModelEntry, lock_dir: Path) -> list[reg.LockedFile] | None:
    path = reg.lock_path(entry.repo_id, lock_dir)
    if not path.is_file():
        return None
    lock = reg.load_lock(entry.repo_id, lock_dir)
    if lock.revision != entry.revision:
        raise reg.ManifestError(
            f"{entry.repo_id}: lock revision {lock.revision[:12]} != manifest revision "
            f"{entry.revision[:12]}; re-run scan"
        )
    return reg.select_files(lock.files, entry.allow_patterns)


# --------------------------------------------------------------------------------------
# --verify-only
# --------------------------------------------------------------------------------------


def verify(
    manifest: reg.Manifest, cache_dir: Path, lock_dir: Path, include_candidates: bool
) -> tuple[str, int]:
    os.environ["HF_HUB_OFFLINE"] = "1"
    header = (
        f"{'repo':48} {'status':9} {'result':13} {'files ok/exp':12} {'size':>10}  "
        f"{'licence':22} notes"
    )
    lines = [header]
    failures = 0
    checked = 0
    for entry in manifest.models:
        if not in_scope(entry, include_candidates):
            continue
        checked += 1
        allowed, _ = reg.licence_decision(entry)
        licence = f"{entry.licence} {'ok' if allowed else 'BLOCKED'}"
        files = _load_lock_files(entry, lock_dir)
        notes: list[str] = []
        if files is None:
            result, counts, size = "NO LOCK", "-", "-"
            notes.append("no lock file; run scripts.models.scan")
            failed = True
        else:
            check = reg.check_model(cache_dir, entry.repo_id, entry.revision, files)
            n_exp = len(files)
            counts, size = f"{len(check.ok)}/{n_exp}", reg.human_bytes(check.expected_bytes)
            if check.mismatched:
                result = "MISMATCH"
                notes.append("hash/size mismatch: " + ", ".join(f.path for f in check.mismatched))
            elif check.healthy:
                result = "OK"
            elif entry.download == "hold" and check.completeness == "metadata-only":
                result = "HOLD"
                notes.append("not downloaded (download: hold)")
            elif check.completeness == "metadata-only":
                result = "MISSING"
            else:
                result = "PARTIAL"
            if check.missing and result != "HOLD":
                shown = ", ".join(f.path for f in check.missing[:3])
                more = len(check.missing) - 3
                notes.append(
                    f"missing {len(check.missing)} ({reg.human_bytes(check.missing_bytes)}): "
                    + shown
                    + (f" (+{more} more)" if more > 0 else "")
                )
            if check.incomplete_blobs:
                notes.append(f"{check.incomplete_blobs} .incomplete blob(s): download in flight?")
            if check.stale_incomplete_blobs:
                notes.append(
                    f"{check.stale_incomplete_blobs} stale partial file(s), "
                    f"{reg.human_bytes(check.stale_incomplete_bytes)} (not deleted)"
                )
            failed = result != "OK"
        if entry.status == "selected" and (failed or not allowed):
            failures += 1
        lines.append(
            f"{entry.repo_id:48} {entry.status:9} {result:13} {counts:12} {size:>10}  "
            f"{licence:22} {'; '.join(notes)}"
        )
    scope = "selected + candidates" if include_candidates else "selected"
    lines.append("")
    lines.append(f"scope: {scope}; models checked: {checked}; selected models failing: {failures}")
    if checked == 0:
        lines.append("nothing to verify (no models in scope)")
    return "\n".join(lines), (1 if failures else 0)


# --------------------------------------------------------------------------------------
# default mode: complete pinned revisions
# --------------------------------------------------------------------------------------


def fetch(
    manifest: reg.Manifest,
    cache_dir: Path,
    lock_dir: Path,
    *,
    include_candidates: bool,
    allow_large: bool,
    dry_run: bool,
) -> int:
    failures = 0
    for entry in manifest.models:
        if not in_scope(entry, include_candidates):
            continue
        name = entry.repo_id
        if entry.download == "hold":
            print(f"HOLD     {name}: download: hold, skipped")
            continue
        allowed, reason = reg.licence_decision(entry)
        if not allowed:
            print(f"BLOCKED  {name}: {reason}")
            failures += 1
            continue
        files = _load_lock_files(entry, lock_dir)
        if files is None:
            print(f"ERROR    {name}: no lock file; run scripts.models.scan first")
            failures += 1
            continue
        check = reg.check_model(cache_dir, name, entry.revision, files)
        if check.mismatched:
            print(
                f"MISMATCH {name}: refusing to overwrite cached files, investigate manually: "
                + ", ".join(f.path for f in check.mismatched)
            )
            failures += 1
            continue
        if not check.missing:
            print(f"OK       {name}: up to date ({reg.human_bytes(check.expected_bytes)})")
            continue
        need = reg.human_bytes(check.missing_bytes)
        if check.missing_bytes > LARGE_DOWNLOAD_BYTES and not allow_large:
            print(
                f"REFUSED  {name}: would download {need} (> 1 GB). Get the project owner's "
                "approval, then re-run with --allow-large"
            )
            failures += 1
            continue
        paths = ", ".join(f.path for f in check.missing)
        if dry_run:
            print(f"WOULD    {name}: download {len(check.missing)} file(s), {need}: {paths}")
            continue
        print(f"FETCH    {name}: downloading {len(check.missing)} file(s), {need}")
        for f in check.missing:
            DOWNLOADER(
                repo_id=name, filename=f.path, revision=entry.revision, cache_dir=str(cache_dir)
            )
        after = reg.check_model(cache_dir, name, entry.revision, files)
        if after.healthy:
            print(f"OK       {name}: complete")
        else:
            print(f"FAILED   {name}: still {after.completeness} after download")
            failures += 1
    return 1 if failures else 0


# --------------------------------------------------------------------------------------
# --bundle
# --------------------------------------------------------------------------------------


def _add_bytes(tar: tarfile.TarFile, arcname: str, data: bytes) -> None:
    info = tarfile.TarInfo(arcname)
    info.size = len(data)
    info.mode = 0o644
    tar.addfile(info, io.BytesIO(data))


def bundle(
    manifest: reg.Manifest,
    manifest_path: Path,
    cache_dir: Path,
    lock_dir: Path,
    out: Path,
    repo_root: Path = reg.REPO_ROOT,
) -> int:
    out = out.expanduser().resolve()
    if out.is_relative_to(repo_root.resolve()):
        print(
            f"REFUSED: bundle path {out} is inside the repository. The bundle lives on separate "
            "storage (weights are never committed)."
        )
        return 1
    if out.exists():
        print(f"REFUSED: {out} already exists; choose a new path")
        return 1
    selected = [e for e in manifest.models if e.status == "selected"]
    if not selected:
        print("REFUSED: no models with status 'selected'; nothing to bundle")
        return 1

    plan: list[tuple[reg.ModelEntry, list[reg.LockedFile]]] = []
    for entry in selected:
        allowed, reason = reg.licence_decision(entry)
        files = _load_lock_files(entry, lock_dir)
        if not allowed or files is None:
            print(f"REFUSED: {entry.repo_id}: {reason if not allowed else 'no lock file'}")
            return 1
        check = reg.check_model(cache_dir, entry.repo_id, entry.revision, files)
        if not check.healthy:
            print(f"REFUSED: {entry.repo_id} does not verify ({check.completeness})")
            return 1
        plan.append((entry, files))

    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(out.name + ".partial")
    sums: list[str] = []
    with tarfile.open(partial, "w") as tar:
        for entry, files in plan:
            base = entry.folder_name
            folder = cache_dir / base
            _add_bytes(tar, f"{base}/refs/main", entry.revision.encode())
            added_blobs: set[str] = set()
            for f in files:
                src = folder / "snapshots" / entry.revision / f.path
                arc = f"{base}/snapshots/{entry.revision}/{f.path}"
                real = src.resolve()
                if real.parent == (folder / "blobs").resolve():
                    blob_arc = f"{base}/blobs/{real.name}"
                    if real.name not in added_blobs:
                        tar.add(real, arcname=blob_arc)
                        added_blobs.add(real.name)
                    link = tarfile.TarInfo(arc)
                    link.type = tarfile.SYMTYPE
                    link.linkname = os.path.relpath(blob_arc, os.path.dirname(arc))
                    tar.addfile(link)
                else:
                    tar.add(real, arcname=arc)
                sums.append(f"{f.sha256 or reg.sha256_file(src)}  {arc}")
            _add_bytes(
                tar,
                f"lock/{reg.lock_path(entry.repo_id, lock_dir).name}",
                reg.lock_path(entry.repo_id, lock_dir).read_bytes(),
            )
        _add_bytes(tar, "manifest.yaml", manifest_path.read_bytes())
        _add_bytes(tar, "SHA256SUMS", ("\n".join(sums) + "\n").encode())
    partial.rename(out)
    print(f"bundle written: {out} ({len(plan)} model(s), {len(sums)} files)")
    print("cold deploy: extract into $HF_HUB_CACHE, then run --verify-only")
    return 0


# --------------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-only", action="store_true")
    mode.add_argument("--bundle", type=Path, metavar="PATH")
    mode.add_argument("--dry-run", action="store_true")
    parser.add_argument("--include-candidates", action="store_true")
    parser.add_argument("--allow-large", action="store_true")
    parser.add_argument("--manifest", type=Path, default=reg.MANIFEST_PATH)
    parser.add_argument("--lock-dir", type=Path, default=reg.LOCK_DIR)
    parser.add_argument("--cache-dir", type=Path, default=None)
    args = parser.parse_args(argv)

    manifest = reg.load_manifest(args.manifest)
    cache_dir = args.cache_dir or reg.hub_cache_dir()

    if args.verify_only:
        report, code = verify(manifest, cache_dir, args.lock_dir, args.include_candidates)
        print(f"HF cache: {cache_dir}")
        print(report)
        return code
    if args.bundle:
        if args.include_candidates:
            parser.error("--bundle only packages selected models")
        return bundle(manifest, args.manifest, cache_dir, args.lock_dir, args.bundle)
    return fetch(
        manifest,
        cache_dir,
        args.lock_dir,
        include_candidates=args.include_candidates,
        allow_large=args.allow_large,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    sys.exit(main())
