# deploy/

Compose files, deployment scripts and the offline bundle.

- Every GPU service declares an explicit memory cap from ADR 0002.
- Secrets come from gitignored local files only. Never commit them.

## Models (`deploy/models/`)

- `manifest.yaml`: the model registry (pinned revisions, licences, status). See ADR 0003.
- `lock/`: the expected per-file hashes for each pinned revision.
- **The offline model bundle (`scripts/models/fetch.py --bundle PATH`) lives on separate storage,
  never in this repository.** The tool refuses any path inside the repo.
