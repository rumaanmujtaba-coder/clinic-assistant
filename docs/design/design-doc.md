# Design document v1: AI Clinic Assistant

- **Status:** v1, Phase 1 part 1 (2026-12-01). Extended in later phases, not rewritten.
- **Owner:** Rumaan Mujtaba
- **Related:** CLAUDE.md (rules), ADR 0002 (memory), ADR 0003 (offline models), ADR 0004 (models,
  guard placement), ADR 0005 (no clinician), ADR 0006 (stack), ADR 0007 (own features), ADR 0008 (SMS),
  [latency-budget.md](latency-budget.md), [urdu-script-convention.md](urdu-script-convention.md).

## 1. Design principles

1. **Models classify and draft; they never speak to patients.** Patients get approved templates
   and approved FAQ passages only (rule 1). Clinical drafts go to staff through `draft → approved`
   (rule 3).
2. **One safety pipeline for every channel.** Chat and voice share one backend *turn engine*.
   Voice is only a transport around it.
3. **Fail closed toward humans.** Any doubt or fault in an AI step escalates or hands over to a
   person (rule 2). The non-AI front-desk paths use no GPU service.
4. **Everything stays on the Spark or the clinic LAN.** There are no hosted APIs and no runtime
   egress (rule 5).
5. **Enforced in the server and database**, never only in the UI.

## 2. System context and components

```mermaid
flowchart LR
  subgraph PAT["Patients"]
    PW["Web chat + web booking<br/>(browser)"]
    PV["Browser voice<br/>(WebRTC)"]
    PT["Phone, optional<br/>(SIP via clinic PBX)"]
  end
  subgraph STF["Staff on clinic LAN (one React app, role-gated)"]
    FD["Front desk console"]
    CL["Clinician console"]
    AD["Admin console"]
  end
  subgraph SPK["DGX Spark: clinic premises"]
    PX["nginx<br/>TLS, static app, only ingress"]
    subgraph APP["Application"]
      BE["Backend (FastAPI)<br/>turn engine, red-flag rules, output gate,<br/>identity, booking, approvals, audit"]
      VO["Voice service (Pipecat)<br/>WebRTC/SIP, Silero VAD, DTMF menu"]
      WK["Worker<br/>outbox, reminders, waitlist, batch jobs"]
    end
    subgraph MOD["Model services (capped, ADR 0002)"]
      LLM["LLM: Qwen3-4B-Instruct-2507-FP8"]
      GD["Guard: Qwen3Guard-Gen-4B"]
      ASR["ASR: whisper-large-v3-turbo + Urdu adapter"]
      TTS["TTS: Kokoro-82M"]
      EMB["Embed + rerank: bge-m3 (candidate)"]
      OD["On demand: whisper-large-v3 batch, doc vision"]
    end
    PG[("Postgres 17 + pgvector<br/>records, artifacts, templates, FAQ,<br/>outbox, audit (append-only)")]
    RD[("Valkey<br/>sessions, locks, pub/sub")]
  end
  PW --> PX
  FD --> PX
  CL --> PX
  AD --> PX
  PX --> BE
  PV -->|"signalling via nginx, media UDP"| VO
  PT --> VO
  VO <-->|"transcripts / template ids"| BE
  VO --> ASR
  VO --> TTS
  BE --> LLM
  BE --> GD
  BE --> EMB
  WK --> OD
  WK --> LLM
  BE --> PG
  WK --> PG
  BE --> RD
  VO --> RD
```

| Component | Responsibility | Needs GPU |
|---|---|---|
| Backend | Turn engine (rules + classifier + guard → template choice), output gate, identity verification, booking, approvals state machine, audit writer, staff APIs | no |
| Voice service | WebRTC/SIP transport, VAD, streaming ASR client, TTS client, **DTMF menu with pre-recorded prompts**, transfer | no (calls ASR/TTS) |
| Worker | Postgres outbox dispatch (SMS goes to the **mock outbox adapter**, ADR 0008), reminders, waitlist offers, note/document drafting jobs | no (calls models) |
| Model services | Inference only. No business logic, no database access | yes |
| Postgres | System of record. Durable queues live here (outbox), not in Valkey | no |
| Valkey | Ephemeral only: live sessions, locks, takeover pub/sub (BSD-3 drop-in for Redis, ADR 0006) | no |

**Non-AI front-desk paths** (web booking, DTMF menu, transfer to a human, callback queue) use
only nginx, the backend, the voice service, Postgres and pre-recorded audio. They never call a
model service.

## 3. Data flows: PHI never leaves the premises

```mermaid
flowchart LR
  subgraph PREM["Clinic premises: PHI stays here"]
    subgraph SPK["DGX Spark"]
      PX["nginx: only ingress"]
      subgraph INT["docker internal network: no egress route"]
        BE["Backend / voice / worker"]
        MS["Model services<br/>HF_HUB_OFFLINE=1, pinned revisions"]
        DB[("Postgres / Valkey")]
        SMS["Mock SMS outbox adapter<br/>staff-visible, nothing leaves (ADR 0008)"]
      end
      CACHE["HF cache<br/>verified against lock files"]
    end
    LAN["Staff PCs"]
    PBX["Clinic PBX (optional)"]
    GSM["Production option, not built:<br/>on-premises GSM modem gateway"]
  end
  PTN["Patient browser / phone"] -->|"HTTPS + WebRTC, inbound"| PX
  PX --> BE
  BE --> MS
  BE --> DB
  MS --- CACHE
  LAN --> PX
  PBX <--> BE
  BE -->|"minimal-content reminder"| SMS
  SMS -.->|"production only: date, time, clinic"| GSM
  GSM -.-> MNET["Mobile network"]
  HUB["Hugging Face Hub"] -.->|"operator, provisioning time only<br/>scan / fetch / offline bundle"| CACHE
  HOSTED["Hosted AI APIs"] -.-|"never: no client, no route"| BE
```

Enforcement:

- **No hosted AI.** No hosted-AI SDKs are dependencies. A test fails on any import of one,
  including Pipecat's hosted-service modules (ADR 0006).
- **No runtime egress.** Application and model containers sit on a docker `internal: true`
  network. nginx is the only published service, and it takes inbound traffic only. Tests run
  with network access blocked.
- **Offline models.** `HF_*_OFFLINE=1`, models are loaded only at pinned revisions, and
  `fetch --verify-only` runs before model services start (ADR 0003).
- **Patients see their own PHI only** after identity verification (section 7), and only through
  approved PHI-bearing templates. **Owner decision 2026-12-07 (ADR 0022):** a verified patient's
  own appointments are also shown as plain data, administrative fields only (provider, date,
  time, location, status), never notes, results or diagnoses; staff-written messages that passed
  the detectors and guard B are shown to the verified patient on the web page.
- **SMS in this project is a mock** (ADR 0008). The outbox adapter writes to a Postgres table
  shown in the front-desk console. Nothing leaves the machine.
- **Minimal-content reminders** (mock now, the GSM modem gateway in production) carry only
  **date, time and clinic**, plus how to confirm or cancel. They never carry the patient name,
  clinician name or specialty, reason for visit, tests, results or any clinical content.
  Anything else is behind a link that requires verification. SMS templates are tagged
  `channel=sms, phi=false`, and a test checks their slot types.
- **Logs** hold ids and hashes, not message text. Transcripts and messages live only in Postgres.

## 4. Turn engine and output gate (all channels)

For every inbound patient turn (a typed message, or a voice transcript, partial or final):

1. **Deterministic red-flag rules run immediately** on every partial and final transcript and on
   every typed message. A hit escalates **at once**. It never waits for the LLM or the guard.
2. In parallel: the **LLM classifier** (intent, slots, red-flag suspicion) and the **inbound
   guard** (Qwen3Guard-Gen-4B; Unsafe **or Controversial** = hit).
3. **Red flag = rules OR classifier.** A classifier error, timeout, low confidence or
   unparseable output counts as a red flag. Once raised, an escalation is stored as an
   append-only event. **No automated component may lower or close it.** Only a clinician
   resolves it, as a new audit entry with a reason, and the original stays unchanged (rule 2).
4. The reply is chosen **only after the rules and the inbound guard have returned** (ADR 0004).
   A guard hit, error or timeout routes the turn to staff.
5. The reply is an **approved template version** with **type-validated slots**, or an **approved
   FAQ passage** retrieved by embedding search. **Slot values come from system data** (database
   values, validated dates and times). They never echo patient-supplied free text.
6. **Output guard: two stages** (CLAUDE.md rule 1, owner decision 2026-12-01). Every outbound
   patient message on every channel goes through one server-side gate in the dispatcher. If any
   check fails or errors, the message is **not sent**.
   - **Stage 1, approval time:** every template and FAQ passage passes the **model guard**
     before it can be approved.
   - **Stage 2, runtime, every message:** deterministic checks.
     - The template or FAQ id is approved and current, and the rendered text matches.
     - Slot values are type-validated and come from system data.
     - The session's verification level allows the template's PHI level, for the same patient.
     - The session is not under human takeover. AI sends are refused while a human holds it.
   - **Runtime model guard** runs on any message containing non-template text, on any channel
     (for example staff-typed chat replies, after-visit summaries). Chat also runs it on every
     message as defence in depth. Voice replies are pure template renders, so they don't wait on
     a second guard call (ADR 0004).
7. Each AI output is written to the **audit log** with its source links, model id and prompt
   version. If the audit write fails, the output is dropped and the turn falls back to a human.

## 5. Voice turn pipeline

```mermaid
sequenceDiagram
  autonumber
  participant C as Caller (WebRTC)
  participant V as Voice service (Pipecat)
  participant A as ASR
  participant B as Backend turn engine
  participant L as LLM classifier
  participant G as Inbound guard
  participant T as TTS
  C->>V: speech
  V->>A: audio chunks (streaming)
  A-->>V: partial transcript
  V->>B: partial transcript
  Note over B: red-flag rules run NOW on every partial
  opt rule hit
    B-->>V: escalate: transfer to human (approved template)
  end
  V->>V: Silero VAD end-of-turn (400 ms)
  A-->>V: final transcript
  V->>B: final transcript
  par rules
    B->>B: red-flag rules (immediate)
  and classifier
    B->>L: short intent call
  and guard
    B->>G: inbound guard, label only
  end
  alt red flag, guard hit, error or timeout
    B-->>V: escalate or hand over (approved template, then transfer or callback)
  else clear
    B->>B: template + typed slots, output gate, audit
    B-->>V: template id + slots
  end
  V->>T: slot audio only (template audio pre-synthesised)
  V-->>C: reply audio
```

**Latency budget** (target **p95 ≤ 1.2 s**, from end of speech to first reply audio; details
and evidence in [latency-budget.md](latency-budget.md)):

| Stage | Measured p50 today | Budget |
|---|---|---|
| End-of-turn (Silero, 400 ms) | ≈0.42 s | 0.40 s |
| ASR (turbo + Urdu adapter) | 0.35 s | 0.20 s (streaming) |
| Red-flag rules | ≈0 | 0.01 s, **never waits** |
| LLM classifier ‖ inbound guard | 1.03 s ‖ 0.72 s | 0.35 s (the reply waits for both) |
| Template + gate | ≈0 | 0.01 s |
| TTS first audio | 0.075 s | 0.08 s |
| Transport | not measured | 0.10 s |
| **Total** | **≈2.0 s** | **≈1.15 s** |

**Guard-wait rule:** the reply waits for the inbound guard. The levers are: cap the guard's
output to the safety label, streaming ASR, VAD tuning, and Phase 4 server tuning. **If p95 still
misses 1.2 s, the gap is reported. The wait is not removed.** A guard timeout escalates, so guard
latency under load also drives escalation volume; Phase 16 measures both.

## 6. `draft → approved` state machines

```mermaid
stateDiagram-v2
  [*] --> draft: AI job or staff creates
  draft --> draft: edit (new version, audited)
  draft --> approved: approve (authorised human role, server-checked)
  draft --> rejected: reject with reason
  approved --> superseded: corrected version approved
  rejected --> [*]
  superseded --> [*]
  note right of approved
    Only approved versions take effect.
    Approved content is immutable.
    A correction is a new draft version.
  end note
```

| Artifact | Drafted by | Approved by | "Takes effect" means |
|---|---|---|---|
| Consultation note | LLM from the consultation transcript (with consent), or the clinician | Treating clinician | Filed as final in the record; visible as final to other staff; usable as the source of an after-visit summary or follow-up |
| Extracted document (referral, lab report) | Extraction model (Phase 10) | Clinician (clinical fields); front desk (demographics only) | Values filed into structured record fields; document marked "filed" |
| Triage result | Rules + LLM from intake | Clinician | Sets queue urgency and booking priority. **Escalations bypass this**: they only route to humans and take effect at once. Server rule: an approved urgency can never be lower than an unresolved escalation |
| Escalation resolution (not a draft) | n/a | **Clinician only** | A new audit entry with a reason. The original escalation is never changed. No automated component can create a resolution |
| Follow-up / referral | LLM suggestion from the approved note | Clinician | Follow-up scheduled, referral letter issued, reminders queued |
| Patient-facing message (after-visit summary, follow-up instructions, new or changed templates and FAQ passages) | LLM draft, or staff | Clinician (clinical content); admin + clinician (templates/FAQ) | Released to the outbox → output gate → sent or shown to the patient |

Per-turn front-desk replies don't need per-message approval. They are renders of **approved
template versions**, and the template itself went through this state machine.

**Server-side enforcement:**

- Transitions happen only through the backend approvals service. The approver's role is checked
  on the server. AI service identities have **no approve permission**: the database role used by
  workers cannot call the approve function.
- Postgres triggers make approved versions **immutable**. State columns are writable only through
  the approval function.
- **Every point of effect re-checks** `state = approved` and the version hash in the same
  transaction: the outbox dispatcher, record filing and the scheduler.
- Every transition is an append-only audit entry. Phase 5 safety tests try every effect with a
  draft and expect a refusal.

## 7. Identity, consent, AI disclosure, human takeover

```mermaid
flowchart TD
  S["Chat opens / call connects"] --> D["AI disclosure (approved template, EN/UR):<br/>automated assistant, no medical advice,<br/>'staff' or 0 = a person, at any time"]
  D --> CN{"Voice: consent to automated<br/>handling and transcription?"}
  CN -->|"no / unclear"| H["Human path: transfer, or DTMF menu, or callback"]
  CN -->|"yes, or chat"| Q{"Does the request need PHI?"}
  Q -->|"no: clinic info, FAQ, new booking"| U["Serve unverified"]
  Q -->|"yes: my appointments, my summary"| V["Verify in code, never by the LLM:<br/>DOB + (one-time code to registered mobile<br/>OR booking reference). Voice: DTMF preferred"]
  V -->|"match"| OK["Session verified for that patient id"]
  V -->|"3 failures"| L["Lock 15 min, hand over to a human"]
  OK --> P["PHI only through approved PHI-bearing templates,<br/>checked by the output gate"]
```

- **Caller ID is a hint, never proof.** Spoken digits are normalised and compared in code.
- **Verification level** is stored server-side per session and bound to one patient id. The
  output gate refuses PHI templates otherwise.
- **Consent records** (Postgres, audited): AI-handled call/chat, messaging channel and language,
  and **ambient consultation capture**. The clinician confirms the patient's verbal consent in
  the clinician console. Without that record, the server refuses consultation audio, and the note
  is written manually. Withdrawal stops capture and withdraws open drafts.
- **Human takeover triggers:** the patient asks; any escalation; a guard hit or error; low
  confidence twice in a row; repeated verification failure; staff choose to take over.
- **Mechanism:** the session mode is set to `human` in Postgres (with a Valkey notify). From then
  on the output gate refuses AI sends for that session. The front desk sees the transcript,
  red-flag reasons and verification status. Voice transfers to a staff browser or PBX extension.
  If no one is free, the patient gets the approved "we will call you back" template and a
  callback-queue entry. For a red flag, they also get the approved emergency-advice template.
  **Staff chat messages also pass the output gate.** If it blocks one, staff phone the patient.
  Staff-written messages (ADR 0022): deterministic detectors AND guard B must pass; otherwise
  "Clinical advice must come from a clinician — please phone the patient", or, with the guard
  unavailable, not sent (fail closed).

## 8. Degradation: front desk never unreachable

| Failure | Patient still gets | Staff still get |
|---|---|---|
| **Guard** down, erroring or slow | AI messaging stops on all channels (fail closed). Chat: banner, booking form, callback request, clinic phone number. Voice: DTMF menu (pre-recorded), transfer, callback | Callback queue, takeover of open sessions |
| **LLM** (classifier) down | Chat switches to buttons (deterministic flows), booking, callback. Any free text already received counts as a red flag (uncertainty escalates) and goes to staff. Voice: DTMF menu, transfer | Escalation queue, manual notes |
| **ASR** down | Voice: DTMF menu, transfer, callback. Chat unaffected | Unchanged |
| **TTS** down | Pre-synthesised template audio plays; replies with slots fall back to the DTMF menu and transfer | Unchanged |
| **Embed/rerank** down | FAQ through Postgres full-text search and a browsable list of approved passages | Unchanged |
| **Voice service** down | SIP: PBX overflow rings the front desk. WebRTC: page shows the clinic phone number and a callback form | Phone as usual |
| **Valkey** down | Live sessions restart; web booking and callback form still work (Postgres) | Consoles reload; queues intact (outbox in Postgres) |
| **Postgres** down | Static page with the clinic phone number; SIP falls through to the front desk. No AI output (it can't be audited) | Paper/phone fallback |
| **Audit write** fails | That AI output is dropped; the turn goes to a human | Alert |
| **Memory pressure / budget exceeded** | Unload order from ADR 0002, guard last. When the guard goes, see row 1 | Note/Q&A features pause first |
| **On-demand models** can't start (preflight) | Unaffected | Notes and documents done manually; jobs wait |
| **Mock SMS adapter** down (production: GSM gateway) | Reminders wait in the outbox and retry | Unchanged |
| **Whole Spark** down | The clinic phone line rings the front desk directly (PBX, outside this system); web is unavailable | Phone and paper |

## 9. Scope: deliberately thin (2-day timeline)

| Thin on purpose | Why / what instead |
|---|---|
| Single node, no HA | The Spark is the deployment. Reachability comes from the non-AI paths and the clinic phone line |
| Browser voice (WebRTC) first; SIP optional | Needs no PBX work for the demo. SIP uses the same pipeline |
| SMS: mock outbox adapter only | Staff-visible, nothing leaves the machine. Production option: on-premises GSM modem gateway (ADR 0008) |
| Own minimal record schema; no EHR/FHIR integration | Patients, appointments, encounters, artifacts, audit only |
| Local accounts with roles; no SSO | Front desk, clinician and admin roles, enforced server-side |
| Small synthetic eval sets, stand-in review | ADR 0005. Indicative metrics only, never "clinically validated" |
| Urdu TTS via Hindi voice + Devanagari | Listening check passed; quality work in Phase 7 |
| No diarization or turn-detection model | Silero VAD only (ADR 0004) |
| Document vision model not chosen | Phase 10; text PDFs first |

**Memory.** We work within the memory available now. The ADR 0002 envelope is 28 GiB, and LLM +
guard alone measure about 29.4 GiB. Development runs one component at a time under the startup
preflight. The resident set must fit after Phase 4 tuning (eager mode, fp8 KV, shorter context,
CPU for small models). **More memory is requested only if truly necessary**, as an owner decision
backed by measurements.

## 10. Decisions and open items (owner)

Decided 2026-12-01:

1. **Output guard is two-stage** (section 4). Added to CLAUDE.md rule 1.
2. **SMS is a mock outbox adapter.** The production option is an on-premises GSM modem gateway
   with minimal content (ADR 0008).
3. **Only a clinician resolves an escalation**, as a new audit entry with a reason. Rule 2
   reworded.
4. **Valkey replaces Redis** (ADR 0006).

Still open: immediate acknowledgement earcon (latency-budget.md); GPL G2P confirmation
(ADR 0004).
