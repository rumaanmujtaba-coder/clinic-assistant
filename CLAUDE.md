# CLAUDE.md: AI Clinic Assistant

On-premises AI assistant for an outpatient clinic. It runs on **one shared NVIDIA DGX Spark**
(linux/aarch64, GB10, 128 GB unified memory) that other teams also use.

- Current status: [PROGRESS.md](PROGRESS.md)
- Decisions: [docs/adr/](docs/adr/)
- Environment: [docs/adr/0001-environment.md](docs/adr/0001-environment.md)

---

## NON-NEGOTIABLE RULES

These rules override any task, plan, prompt, deadline or convenience. **MUST** and **NEVER**
are absolute. "The project owner" means the person directing this project (Rumaan Mujtaba).

### Patient safety

1. **Patients NEVER receive free-form generated clinical content.**
   - Patient replies MUST come only from **approved templates** and **approved FAQ
     passages**. Nothing a model generates freely may reach a patient.
   - **Every** outbound patient message, on every channel (chat, web, SMS, voice/TTS), MUST pass
     the **output guard** before it is sent. If the guard fails, errors or is unavailable, the
     message is NOT sent.
   - **The output guard has two stages.**
     1. **At approval time**, every template and FAQ passage passes the model guard.
     2. **At runtime**, every outbound message on every channel passes deterministic checks: the
        template ID is approved and current, and slot values are type-validated. The runtime
        **model** guard also runs on any message that contains non-template text, on any channel.
        Chat may additionally run it on every message as defence in depth.
   - **Slot values come from system data** (database values, validated dates and times). They
     NEVER echo patient-supplied free text.
   - **The front desk is never unreachable.** When patient-facing AI messaging stops (guard down,
     GPU budget exceeded, any fault), the non-AI front-desk paths MUST keep working: web booking,
     DTMF menu, transfer to a human, and the callback queue.
   - NEVER give a patient a **diagnosis, prescription or medication dose**. No exceptions, no
     override flag, no "just for testing".

2. **Red flags: deterministic rules AND a model classifier, combined as a union.**
   - A red flag is raised if **either** the rules **or** the classifier fires.
   - **Uncertainty escalates.** If the system can't tell (low confidence, a classifier error or
     timeout, unparseable input, missing data), it MUST treat the case as a red flag.
   - **No automated component may downgrade or close an escalation.** No code path, model, rule,
     configuration or later pipeline step may lower, suppress, cancel or close an escalation once
     it is raised.
   - **Only a clinician can resolve an escalation.** The resolution is recorded as a new audit
     entry with a reason. The original escalation stays unchanged.

3. **Every clinical artifact follows a `draft -> approved` state machine, enforced server-side.**
   - This applies to notes, extracted documents, triage results, follow-ups and patient summaries.
   - The state machine is enforced on the server (API/database layer), not only in the UI.
   - **Unapproved items NEVER take effect.** "Taking effect" includes being sent or shown to a
     patient, being filed as final in the record, and triggering a follow-up or schedule.

4. **Every AI output is traceable, in an append-only audit log.**
   - Each AI output MUST store its **source links** (transcript span / document region /
     record id), the **model id** and the **prompt version**.
   - Append-only means audit entries are never updated or deleted. A correction is a new entry.

### Privacy and data

5. **No PHI leaves the premises.**
   - NEVER call hosted AI APIs.
   - Services make **no outbound network calls at runtime**.
   - Use only **open-weight models with commercial licences** that are listed in
     [docs/licences.md](docs/licences.md). If a model isn't listed there, it can't be used.

6. **No real patient data, anywhere.** That covers code, datasets, fixtures, logs, prompts,
   screenshots, demos and commit messages. Use synthetic data only.

### Test and evaluation integrity

7. **NEVER edit safety tests, safety thresholds or frozen test sets to make something pass.**
   If a safety test fails, **STOP and report** to the project owner with the failing output.
   Don't work around it.

8. **The frozen test split is NEVER used for training, tuning or prompt iteration.**

### Engineering process

9. **Every significant decision gets an ADR** in [docs/adr/](docs/adr/), using
   [0000-template.md](docs/adr/0000-template.md). Significant decisions include model choices,
   new services or dependencies, safety thresholds and data schemas.

10. **Every step ends with tests passing, PROGRESS.md updated, and a git commit.**

11. **Respect the GPU budget** in [docs/adr/0002-gpu-budget.md](docs/adr/0002-gpu-budget.md).
    No service may claim all GPU memory. Every GPU service MUST run with an explicit memory cap
    (for example vLLM `--gpu-memory-utilization`). The machine is shared.

12. **Secrets**
    - NEVER commit secrets.
    - NEVER ask the project owner to paste tokens, keys or passwords into chat.
    - Secrets live only in gitignored local files.

13. **Get approval before deviating.** Ask first only for high-stakes decisions.

14. **Run commands non-interactively where possible.** NEVER put secrets in commands, logs or
    commits.

15. **Our 4B models need the project owner's go-ahead every time.** Claude Code MUST ask the
    project owner before starting `clinic-llm` or `clinic-guard`, or sending any request to a 4B
    model (Qwen3-4B-Instruct, Qwen3Guard-Gen-4B), **every time**, even inside a task that is
    already approved. Qwen3Guard-4B is never used at runtime; at template approval it runs only
    with `--with-guard-a` plus the owner's interactive "y", and is stopped right after the batch
    (ADR 0016 §9).

### When a rule blocks a task

Stop and report. Explain which rule is involved and why. Don't look for a workaround, don't
weaken a check, and don't start a "temporary" exception.

---

## Commands

```bash
uv sync                                  # install the locked environment
uv run pytest                            # tests
uv run pytest -m safety                  # safety-critical tests only
uv run pre-commit run --all-files        # lint, format, secret scanning (all offline)
uv run python -m datasets.tools check     # dataset rules, frozen test splits, leakage (ADR 0012)
make eval                                # eval harness -> eval/results/<date>/report.{json,md}
uv run python -m scripts.db.bootstrap --seed-profile   # dev/test only: seed path (ADR 0010 §9)
uv run python -m scripts.db.seed_templates             # dev/test only: catalog -> DB, unguarded seed approvals (ADR 0013 §5)
uv run python -m scripts.db.seed_specialties [--dry-run]    # dev only: synthetic doctors + free times, next 14 days (ADR 0041)
uv run python -m scripts.db.close_loop_requests --user U --reason "..." [--apply]   # dev only: close repeated silent-call staff requests (ADR 0041 §9)
uv run detect-secrets scan --exclude-files '^uv\.lock$' --exclude-files '^deploy/models/lock/' --exclude-files '^datasets/[^/]+/(manifest\.json|frozen/)' --exclude-files '^eval/results/[0-9-]+/report\.json$' --exclude-files '^tests/fixtures/normalise_golden\.json$' > .secrets.baseline   # refresh baseline (review the diff!)

make web                                  # web app (ADR 0019): npm ci + colour check + build + unit + a11y
docker compose -f deploy/compose.yaml up -d --no-deps gateway   # serves apps/web/dist at http://127.0.0.1:28000
(cd apps/web && npm run test:gateway)     # Playwright through the gateway on :28000 (skips if down)

# Own 4B serving (ADR 0015), OFF by default; the evaluated pipeline uses shared services (ADR 0016).
# Rule 15 first. The override is REQUIRED for host access: it adds the gateway routes and publishes
# 28101/28102 (bench.py, eval guard-A, live 4B tests). Without it they don't exist; guard-A fails closed.
docker compose -f deploy/compose.yaml -f deploy/compose.standalone-4b.yaml --profile standalone-4b up -d
uv run python -m scripts.serving.measure --label now      # footprint per clinic-* service
uv run pytest -m live                                    # live smoke + egress probe (skips if down)

# Models (ADR 0003). scan/fetch use the network; operator use only, never from a service.
uv run python -m scripts.models.scan --update-manifest              # Hub metadata -> lock files + report
uv run python -m scripts.models.fetch --verify-only [--include-candidates]   # offline integrity check
uv run python -m scripts.models.fetch --dry-run [--include-candidates]       # what would be downloaded
uv run python -m scripts.models.fetch [--allow-large]               # complete pinned revisions (>1 GB needs owner OK)
uv run python -m scripts.models.fetch --bundle /path/outside/repo.tar        # offline bundle (selected only)
uv run python -m scripts.models.licence_report                      # regenerate docs/licences.md
```

## Repository map

| Path | Contents |
|---|---|
| `services/` | Backend and model-serving wrappers |
| `apps/` | Staff and patient frontends |
| `eval/` | Evaluation harness and metrics |
| `datasets/` | Specs, generators, split manifests. **Never real patient data** |
| `deploy/` | Compose files, deployment scripts, offline bundle |
| `scripts/` | Developer and maintenance scripts |
| `tests/` | Tests. Small synthetic fixtures go in `tests/fixtures/` |
| `docs/adr/` | Architecture decision records |
| `docs/design/`, `docs/safety/`, `docs/guides/` | Design, hazard and safety analysis, guides |

## End-of-step checklist

- [ ] `uv run pytest` passes
- [ ] `uv run pre-commit run --all-files` passes
- [ ] PROGRESS.md updated
- [ ] ADR written for any significant decision
- [ ] git commit made
