# ADR 0003: Offline, pinned, licence-checked models

- **Status:** Accepted
- **Date:** 2026-12-01
- **Deciders:** Rumaan Mujtaba

## Context

CLAUDE.md rule 5 says three things: no PHI leaves the premises, services make no outbound network
calls at runtime, and only open-weight, commercially licensed models listed in `docs/licences.md`
may be used.

Hugging Face libraries contact the Hub by default. They check for newer revisions, resolve `main`,
and download missing files. Any of these is an outbound call from a service, and it can also
silently change the model that is running.

The shared HF cache (`~/.cache/huggingface/hub`) contains folders downloaded by several people at
different times. Some are complete, some partial, and some hold only metadata.

## Options considered

1. **Let services resolve models from the Hub at startup.** This is simple, but it breaks rule 5,
   it isn't reproducible, and it fails on an air-gapped deploy.
2. **Copy model files into our own directory tree.** This duplicates tens of GB on a shared
   machine and loses the standard HF cache layout that vLLM, transformers and pyannote expect.
3. **Pinned manifest + lock files + the standard HF cache in offline mode** (chosen).

## Decision

1. **Registry.** `deploy/models/manifest.yaml` lists every model relevant to the project. Each
   entry has a slot, repo id, **pinned 40-character revision**, licence, commercial use, status
   (candidate / selected / rejected), download mode (auto / hold), completeness, size and
   `allow_patterns`. `deploy/models/lock/*.json` records the expected size and sha256 (LFS files)
   or git blob sha1 (other files) of every file in each pinned revision.
   Lock files are excluded from detect-secrets, because they hold only public checksums. A test
   enforces that they contain nothing else. The manifest stays scanned, and its revision hashes are
   recorded in `.secrets.baseline` as audited false positives.
2. **Licence policy.** The allowlist is `apache-2.0`, `mit`, `bsd-*` and `cc-by-4.0`. Any other
   licence needs a `licence_override` with a written justification, and unknown licences are
   blocked. `scripts/models/fetch.py` enforces this. `docs/licences.md` is generated from the
   manifest by `scripts/models/licence_report.py`, and a pre-commit hook fails if it is stale.
3. **Runtime is offline.** Every service runs with:

   ```
   HF_HUB_OFFLINE=1
   TRANSFORMERS_OFFLINE=1
   HF_DATASETS_OFFLINE=1
   ```

   Services load models only at the manifest-pinned revision from the local cache. They never
   pass `main` or use a floating tag, and they never call download APIs.
4. **Only provisioning tools touch the Hub.** These are `scripts/models/scan.py` (metadata only)
   and `scripts/models/fetch.py` (default mode). An operator runs them at provisioning time.
   Services never call them. Downloads over 1 GB need `--allow-large`, and the project owner
   must approve them first. Nothing in the cache is ever deleted or overwritten. Mismatched files
   are reported, not replaced.
5. **Integrity check before use.** `fetch.py --verify-only` runs fully offline. It hashes every
   expected file against the lock and fails (exit 1) if any `selected` model is missing, partial
   or mismatched. Deployment runs it before starting model services.
6. **Cold deploy.** `fetch.py --bundle PATH` writes a tar of the `selected` models in HF hub layout,
   with `SHA256SUMS`, the manifest and the lock files. **The bundle lives on separate storage.**
   The tool refuses any output path inside the repository, and weights are never committed. To
   deploy: extract into `$HF_HUB_CACHE`, then run `--verify-only`.
7. **Weights that ship inside pip packages.** One example is Silero VAD (`silero-vad`, MIT). These
   aren't Hub models. They are pinned by `uv.lock`, which records the exact version and hashes, and
   are listed under **Libraries** in `docs/licences.md`.

## Consequences

- Model changes become explicit, reviewable diffs to the manifest and lock files.
- Pinned revisions can be garbage-collected on the Hub side. The offline bundle is the long-term
  copy.
- Some cached models are pickled (`.bin`, `.pt`, `.pth`): bge-m3, Kokoro and the pyannote parts.
  Loaders must use `weights_only=True` or the safetensors equivalents.
- Gaps:
  - `ocr_vlm` has no candidate yet. That will be decided in Phase 10.
  - `vad` is covered by the Silero VAD library.
- The cache is shared with other users. A different user can still change files under `~/.cache`.
  `--verify-only` detects this, but it can't prevent it.

## Evidence

- `scripts/models/scan.py` run of 2026-12-01 (see PROGRESS.md 0.3). It covered 20 cache folders,
  checked against Hub metadata for the revision present.
- `scripts/models/fetch.py --verify-only --include-candidates` report of 2026-12-01.
- Offline tests in `tests/models/` cover allowlist rejection, override justification,
  idempotency, checksum mismatch, partial-folder classification and the bundle path guard. All
  network access is blocked in those tests.
