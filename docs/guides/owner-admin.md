# Owner and administrator guide

For the project owner and whoever runs the clinic server (DGX-3). Run every command from the
repository root, `~/rumaan/clinic-assistant`. **Never put a password, token or key on a command
line, in a file you commit, or in chat** (CLAUDE.md rules 12 and 14). The tools below ask for
passwords at a hidden prompt.

## 1. Start the stack after a reboot

The clinic containers (`clinic-postgres`, `clinic-valkey`, `clinic-backend`, `clinic-egress`,
`clinic-gateway`) restart on their own when Docker starts. To make sure they are up:

```bash
docker compose -f deploy/compose.yaml --profile app up -d
docker compose -f deploy/compose.yaml --profile app ps
```

Then check:

```bash
curl -s http://127.0.0.1:28080/health                                   # {"status":"ok","db":"ok","valkey":"ok"}
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:28000/login   # 200
uv run python -m scripts.audit.verify_chain                             # audit hash chain; exit 1 = break
```

**Never add `--profile standalone-4b`** here: that starts our own 4B models (rule 15, §6).

**If it goes wrong**
- `/health` says `"status":"degraded"` (Valkey down): live sessions suffer, the system stays up.
  `docker compose -f deploy/compose.yaml up -d valkey`.
- `/health` returns 503 (database down): `docker compose -f deploy/compose.yaml up -d postgres`,
  wait 30 s, check again. The front desk uses phone and paper meanwhile.
- The web page is blank: rebuild the web app and recreate the gateway:
  `make web` then `docker compose -f deploy/compose.yaml up -d --no-deps gateway`.
- `verify_chain` reports a break: **stop and treat it as an incident.** Don't "repair" the log
  (it is append-only by design). Note the output and investigate.

**[VERIFY]** The voice services (ASR/TTS, Phase 7) are being added to `deploy/compose.yaml` now;
this section may need an extra step once they land.

## 2. Check the shared model endpoints

The AI models run on the other team's DGX-4. We reach them only through `clinic-egress`, at
172.20.0.1 ports 8103 (chat 30B), 8105 (embed) and 8106 (rerank). Read-only checks:

```bash
curl -s -m 5 http://172.20.0.1:8103/v1/models | python3 -m json.tool | grep -E '"(id|root)"'
curl -s -m 5 http://172.20.0.1:8103/version
curl -s -m 5 http://172.20.0.1:8105/v1/models | python3 -m json.tool | grep -E '"(id|root)"'
curl -s -m 5 http://172.20.0.1:8106/v1/models | python3 -m json.tool | grep -E '"(id|root)"'
```

Expected for 8103: id `qwen-chat`, root `Qwen/Qwen3-30B-A3B-Instruct-2507-FP8`, and the vLLM
version pinned in `services/models/shared.py`. The backend checks the same thing at start and
every 3 minutes. On any mismatch or failure it marks the endpoint **unavailable** and sends
nothing: AI features go off with a notice, and booking and red-flag rules keep working.

**If it goes wrong**
- No answer / 502: DGX-4 or the LAN path is down. **Never start, stop or restart the other team's
  containers** (H18-C6). Tell them, and expect degraded mode (§7).
- A different root or version: the other team changed their server. The app is already refusing
  it. Don't edit the pin to make it pass; record it and decide with an ADR.

## 3. Approve templates (guard B)

Patients only ever get **approved** templates. Each template form (English display/voice, Urdu
display/voice) must get a `safe` verdict from guard B (the shared 30B with the approval prompt)
before a clinician approves it. The tool does both, and records every verdict in the database.

```bash
export $(grep '^LLM_URL=' deploy/.env) && uv run python -m services.approval_tool.approve --approver rumaan --keys KEY1 KEY2
```

- `--approver` is your clinician username. In dev/test the tool opens a 15-minute session for it
  and closes it afterwards.
- Leave out `--keys` to check the whole catalog (`services/safety/templates/catalog.yaml`).
  Templates already approved with a `safe` verdict on the same content are skipped.
- Output is template keys, versions and verdict labels only.
- **Don't add `--with-guard-a`** unless you have decided to run the 4B guard for this batch
  (rule 15, §6).

**Outcomes**
- All forms `safe` → a new approved version; it takes effect at once.
- Any form `unsafe`, `controversial` or an error → the version stays a **draft** and never takes
  effect. Read why, fix the wording in the catalog and run again. If you are sure it is a false
  positive, see §4.

**Waiting for your approval run** (from PROGRESS.md; until approved, these fail closed):
- 6 Phase 8 templates: `intake.onset intake.severity intake.history intake.complete
  chat.urgent_same_day_offered chat.urgent_call_today`
- 16 chat/FAQ templates: `chat.welcome chat.menu chat.slots_offered chat.no_slots
  chat.verify_needed chat.appointments_listed chat.transfer_requested
  chat.clinical_question_handoff chat.staff_joined chat.ai_resumed chat.goodbye faq.hours
  faq.location faq.fees faq.preparation faq.services`
- **[VERIFY]** 4 SMS templates (`booking.confirmed_sms booking.rescheduled_sms
  booking.cancelled_sms waitlist.offer_sms`): approval command handed over in Phase 6 part 2a;
  check whether it was run.

## 4. Single-owner override and withdrawal

### Override: approve a template guard B rejected

**Use it only when all of these hold:**
- guard B's recorded verdict on the current draft is exactly `unsafe` (from §3);
- you have read every form, and you judge the verdict a false positive (for example Urdu wording
  whose English twin was rated `safe`);
- the content has no diagnosis, dose, medicine or prescription. The tool runs the deterministic
  checks on every form and **refuses** on any finding, or on a script it cannot read.

**Never use it** for runtime messages (there is no path), to work around a suspected guard bias
(that is fixed with a new guard prompt version, H19-C6), or to save time.

```bash
uv run python -m services.approval_tool.owner_override --key KEY --approver rumaan
```

The tool shows every rendered form, the kept B verdict and the statement **"single owner
approval — no independent second check"**. Write a justification (at least 20 characters), type
the key to confirm, and enter **your own** password.

**What gets recorded:** an append-only override row (approver, role, time, justification, the
kept `unsafe` verdict, the deterministic result `pass`), an audit entry, and the approved
version. Postgres re-checks all of it at approval **and every time the template is used**. If
your account is deactivated, the override stops taking effect. This is residual risk **RR-03**:
nobody independently checks your override.

### Withdrawal: take an approval back

**Use it when** an approved version should no longer be used: wrong content, an approval that
was not properly independent, or a guard or detector problem found later.

```bash
uv run python -m services.approval_tool.withdraw --key KEY --version N --approver rumaan
```

It asks for the reason (at least 20 characters; or pass `--reason "..."`), the key as
confirmation, and your password. **What gets recorded:** a withdrawal row with the reason, every
override row of that version marked *superseded* (the originals are kept), and an audit entry.
The version never takes effect again. Patients get the fallback for that purpose (for
`safety.emergency_advice`: staff alerts plus `safety.ai_unavailable_handoff` with 1122/115).
Re-approval is always a **new** version.

### After either one: refresh the listing

```bash
uv run python -m scripts.audit.list_template_overrides --update-doc docs/safety/safety-case.md
```

Then commit `docs/safety/safety-case.md`.

## 5. Accounts

### Add a clinician account (dev/test only)

The person the account is for must be at the keyboard: **they** type the password (at least 12
characters) at the hidden prompt.

```bash
uv run python -m scripts.db.add_clinician --username NAME --display-name "Full name"
```

It refuses in production and without a terminal, and it records `user.created` in the audit log.

### Add any staff account: front desk, nurse, clinician, admin (ADR 0039 §6)

```bash
uv run python -m scripts.db.add_staff --username NAME --role front_desk --display-name "Full name" --requested-by rumaan
```

Same rules: the account holder types the password twice at a hidden prompt (at least 12
characters, not the username or name); refused in production, without a terminal, and for a
username that already exists. Audited (`user.created`). After 5 wrong passwords in 15 minutes a
username is locked for up to 15 minutes; `scripts.db.reset_password` also unlocks it.

### Deactivate an account

```bash
uv run python -m scripts.db.deactivate_user --username NAME --reason "Left the clinic on 2026-12-31; access no longer needed." --requested-by rumaan
```

- The reason needs at least 20 characters.
- The account can no longer log in or act through a session, and its open sessions are revoked.
  It can't approve, and any template override it made **stops taking effect**.
- **It cannot be re-activated.** Create a new account if needed.
- Recorded: an append-only deactivation row and a `user.deactivated` audit entry.

## 6. The 4B rule (CLAUDE.md rule 15)

Our own 4B models (`Qwen3-4B-Instruct`, `Qwen3Guard-Gen-4B`; services `clinic-llm` and
`clinic-guard`) are **off by default**, and the evaluated pipeline doesn't use them.

- Claude Code must ask you **every time** before starting them or sending them a request, even
  within an approved task.
- Qwen3Guard-4B is **never** used at runtime. At template approval it runs only with
  `--with-guard-a` **and** your interactive "y", and is stopped right after the batch.
- If you do start them (your decision):

```bash
docker compose -f deploy/compose.yaml -f deploy/compose.standalone-4b.yaml --profile standalone-4b up -d
docker compose -f deploy/compose.yaml --profile standalone-4b stop llm guard              # afterwards
docker compose -f deploy/compose.yaml up -d --no-deps gateway                              # back to the default gateway
```

## 7. The shared-model capacity limit

The shared 30B serves **at most 4 requests at once**, and every patient message needs 2 (red-flag
classifier and guard B). Measured (ADR 0018 §11):

| Load | Messages that failed safe to a person |
|---|---|
| 1 chat or voice at a time | 0/40 |
| 10 chats at once | 41/80 (51 %) |
| 10 voice at once | 77/80 (96 %) |

**What it means for patients:** nothing unsafe gets through. When the checks can't run in time,
the patient is handed to staff ("AI check unavailable") and the red-flag rules still run. But
under load **the AI layer is effectively off**, and the front desk gets many more hand-offs.
Staff should expect that at busy times.

Options, pending your action: (a) the other team raises `--max-num-seqs` (requested); (b) our own
30B on DGX-3 (standalone profile, needs memory budget approval under ADR 0002/0017).

## 8. Where things are recorded

| What | Where |
|---|---|
| Audit log (every AI output, approval, override, withdrawal, account change, escalation action) | Postgres table `clinic.audit_log`, append-only and hash-chained. Check: `uv run python -m scripts.audit.verify_chain`. The **Audit log** admin screen is not built yet (Phase 13). **[VERIFY]** how you prefer to query it directly (database owner connection from `deploy/.env`) |
| Template override listing | `uv run python -m scripts.audit.list_template_overrides` (prints Markdown; `--format json` for JSON). The current list is in [docs/safety/safety-case.md](../safety/safety-case.md) and in every eval report |
| Safety case and residual risks | [docs/safety/safety-case.md](../safety/safety-case.md), [docs/safety/hazard-log.md](../safety/hazard-log.md) |
| Evaluation reports | `eval/results/<date>/report.md` |
| Decisions | [docs/adr/](../adr/) |
| Current status and open owner actions | [PROGRESS.md](../../PROGRESS.md) |
