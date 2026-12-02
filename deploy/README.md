# deploy/

Compose files, deployment scripts and the offline bundle.

- Every GPU service declares an explicit memory cap from ADR 0002.
- Secrets come from gitignored local files only. Never commit them.

## Data platform (`compose.yaml`, ADR 0010)

```bash
uv run python -m scripts.db.init_env              # deploy/.env with generated secrets (never printed)
docker compose -f deploy/compose.yaml up -d       # clinic-postgres :25432, clinic-valkey :26379 (127.0.0.1)
uv run python -m scripts.db.bootstrap             # service roles (SCRAM verifiers) + alembic upgrade head
uv run python -m scripts.db.seed_users            # one user per role; passwords only in deploy/.env
uv run python -m scripts.audit.verify_chain       # audit hash-chain check (exit 1 on a break)
```

- Memory: Postgres 1536 MiB, Valkey 256 MiB, backend 768 MiB (`--profile app`) = 2.5 GiB of the
  4 GiB infrastructure line (ADR 0002).
- `bootstrap --rotate-superuser` rotates the Postgres superuser password.
- Tests create and drop their own `clinic_test_<pid>` databases; the containers must be running.

## Models (`deploy/models/`)

- `manifest.yaml`: the model registry (pinned revisions, licences, status). See ADR 0003.
- `lock/`: the expected per-file hashes for each pinned revision.
- **The offline model bundle (`scripts/models/fetch.py --bundle PATH`) lives on separate storage,
  never in this repository.** The tool refuses any path inside the repo.

## Own 4B model serving (`compose.yaml` profile `standalone-4b`, ADR 0015; not the evaluated pipeline, ADR 0016)

```bash
docker compose -f deploy/compose.yaml --profile standalone-4b up -d   # own 4B LLM + guard (off by default, ADR 0016)
uv run python -m scripts.serving.measure --label now                  # per-service footprint
uv run python -m scripts.serving.bench --out eval/serving/<date>/latency.json
uv run pytest -m live                                                 # smoke + egress probe
docker compose -f deploy/compose.yaml --profile standalone-4b stop llm guard
```

- Every service is on `clinic-internal` (`internal: true`). `clinic-gateway` (nginx) is the only
  container on `clinic-edge` and the only one publishing ports, all on 127.0.0.1:
  25432 postgres, 26379 valkey, 28080 backend, 28101 llm, 28102 guard.
- `deploy/vllm/entrypoint.sh`: preflight (MemAvailable ≥ pool cap + 6 GiB, offline env, explicit
  GPU cap), then a warm-up request; healthy only after the warm-up answered.
- Measured footprint: LLM 11.0 GiB, guard 12.6 GiB, infrastructure 0.2 GiB (ADR 0002).
