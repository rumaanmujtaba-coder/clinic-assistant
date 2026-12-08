# ADR 0026: The voice call (browser phone, own orchestrator, identity, keypad, staff takeover)

- **Status:** Accepted (owner decisions 2026-12-08; items marked *pending* are not yet decided)
- **Date:** 2026-12-08
- **Deciders:** Rumaan Mujtaba (owner); proposed by Claude Code
- **Amends:** ADR 0006 (voice stack: Pipecat not used)

## Context

Phase 7 part 2 adds a spoken channel: a browser "phone" at `/call` (patient shell), served by
`clinic-voice`, using our own speech services (ADR 0025: clinic-asr streaming partials + Silero
VAD 400 ms; clinic-tts Kokoro with pre-synthesised template audio). Constraints: rule 1 (patients
hear only approved templates that passed the outbound gate; the front desk is never
unreachable), rule 2 (rules ∪ classifier, uncertainty escalates, nothing downgrades), rule 4
(audit), rule 5 (no egress), rule 6 (synthetic audio only), rule 11 (GPU budget: 4 ASR streams).

## Options considered

1. **Pipecat** (ADR 0006's choice). Pros: mature frame pipeline, barge-in helpers. Cons: a large
   dependency for what we need; its processors assume a free-text LLM reply path we must never
   have (rule 1); hosted-service modules must be banned by test; WebRTC (aiortc) + TURN on site.
2. **Own asyncio orchestrator over a WebSocket** (chosen). Pros: ~600 lines, every I/O behind a
   port (tested without audio/GPU/DB/model), the ONLY output is gate-passed `Utterance`s, the
   safety order (rules on every partial, emergency interrupt, key 0) is explicit code. Cons: we
   own barge-in/pacing; no SIP/PSTN yet.

## Decision

§1 **Transport.** Browser ↔ gateway `/voice/` (WebSocket) ↔ clinic-voice (clinic-internal only).
PCM16 16 kHz in; PCM16 24 kHz out, paced to real time with a 0.25 s lead; `stop` flushes the
browser buffer. `Permissions-Policy: microphone=(self)`.

§2 **Pipecat not used (amends ADR 0006).** Owner-approved 2026-12-08. Reason: the voice path must
have exactly one output source (gate-passed approved templates; staff text after the staff
checks), and the safety ordering must be auditable code; a small orchestrator does this with no
new dependency beyond `websockets` (BSD-3-Clause, `docs/licences.md`).

§3 **Call opening and consent (owner-approved).** AI disclosure + transcript consent + language
(EN then UR template audio). Key 1/"yes" = English; key 2/"haan"/"urdu" = Urdu; "no" = declined;
no answer twice = declined. **Declined: no audio goes to ASR** and nothing is transcribed; the
caller still gets the **keypad menu** and **staff transfer** (front desk never unreachable).
**Call audio is never stored**; the transcript is the record (the disclosure says so).

§4 **Order of authority.** Partial → red-flag RULES at once (own DB connection); an emergency on
a partial interrupts playback and speaks the emergency template + hand-off offer (once per
call). Final → the chat brain on channel `voice` (rules ∪ classifier v5, guard B, intent,
constrained replies). Key 0 / "staff" → transfer in every state (H13-C5). **Emergency, urgent
and AI-unavailable templates are not interruptible** by barge-in (owner-approved); the caller
can press 0 or say "staff" right after.

§5 **Suspect transcripts (H01-C10).** A final flagged `suspect` by clinic-asr (noise at the end
of speech) is never acted on as an intent, consent, identity answer, keypad or staff word. The
rules run on it (they may only raise) and the caller is asked again (`voice.repeat`).

§6 **Identity by voice (item 6).** Booking an offered time, or anything about the caller's own
appointments, needs a verified caller: identifier (MRN digits, or registered phone; spoken in
English / Urdu / Roman Urdu, or typed on the screen) → date of birth (spoken or DDMMYYYY) →
one-time code by SMS to the REGISTERED phone (spoken or typed). Same `IdentityVerifier` as the
web (same answer whether or not details matched; 3 failures lock; audited without identifiers).
Parsing is closed-world (`services/voice/spoken.py`): anything that does not parse leaves the
identity flow and goes through the full pipeline (rules ∪ classifier), never guessed. A parsed
answer is a constrained reply: rules only (ADR 0024 §2.1). **Identifiers, dates of birth and
codes are never stored as transcript** (a placeholder row is). DTMF 0 stays "staff", so digits
are typed in a separate on-screen entry field (a SIP/DTMF design is needed when PSTN lands).
Once verified the call is bound to the patient and **booking is self-service** (Scheduler,
`booked_via = voice`, `booking.appointment_confirmed` spoken). The temporary "voice booking →
staff" rule is lifted. **Own appointment (owner decision 2026-12-08):** a verified caller hears
the next appointment (`voice.appointment_next`, `phi_level: phi`, slots provider / date / time
only: H12-C3) and can change it (one free time offered, key 1 / "yes" → rescheduled) or cancel it
(key 2 / "cancel"). The gate refuses the PHI template without a verified session, and the
cancel/change replies are refused for an unverified caller (→ identity first): safety tests
`tests/safety/test_h12_c4_voice_appointment.py`. Safety fixture (narrow, owner-approved): only
voice templates marked `phi_level: phi` may carry slots, and only H12-C3 administrative types;
every other `voice.*` template keeps the no-slots assumption (asserted by the same tests).

§7 **Keypad menu (item 7).** When ASR is unavailable (at start or mid-call), the AI is
unavailable, consent was declined, or the caller chooses it ("keypad" or the on-screen button):
"1 book, 2 cancel or change, 0 staff". 1/2 → a `voice_callback_request` front-desk alert and
`voice.keypad_callback`; 0 → transfer. No AI, no transcript. The call never dead-ends.

§8 **Staff takeover (item 8).** The console lists calls (badge "Call"), polls the live
transcript every 2 s; staff take over (`voice.staff_joined` spoken), type replies that pass the
existing staff-message checks (deterministic + guard B on the shared 30B; fail closed), which
clinic-voice speaks by runtime TTS (English only: Urdu script has no TTS form → 422
`voice_english_only`). While staff hold the call the AI says nothing; the caller's speech is
transcribed and the rules still run. **Hand-back is refused (409 `emergency_open`, audited as
`voice.handback_blocked`) while an emergency escalation is open** on the call (rule 2). Applies
to calls only; chat hand-back is unchanged.

§9 **Template audio re-synthesis (item 9).** Approval (`approve.py`, owner override, dev seed)
re-renders the audio of exactly the newly approved voice-channel versions
(`services/speech/resynth.py`); TTS down → approval stands, outcome `pending` + audited, runtime
TTS of the same gate text is used meanwhile (stale audio is never spoken: H03-C12).

§11 **No silence (owner decision 2026-12-08).** Every answered caller turn arms a watchdog: no
reply queued 1.5 s after the turn → the approved `voice.one_moment` ("one moment please"); still
none at 6 s → the call goes to staff (`voice.transfer` + `voice_turn_timeout` alert, emergency
severity if the latch is at emergency; audited `voice.turn_timeout`), the late reply is dropped;
nobody takes the call within 30 s → keypad menu. Hold and hand-off run on the rules brain (own DB
connection), so a stuck model turn cannot delay them.

§12 **One-word consent answers (owner decision 2026-12-08).** "yes / no / haan / nahi / ji" and
their Urdu-script forms (ہاں، جی، نہیں، جی ہاں، جی نہیں), with trailing punctuation, answer the
consent prompt, and only that prompt (elsewhere they are ordinary turns). ASR mishearings
("No." → "Now,", "Haan" → "خان" in the 2026-12-08 probe) are NOT added: never guessed; the
caller is asked again, then the keypad menu and staff are offered.

§10 **Capacity.** 4 concurrent calls (= clinic-asr streams, ADR 0025 GPU line). A 5th caller gets
`busy` and the page's front-desk fallbacks (phone, web booking). Raising it is a GPU-budget
decision (*pending*, needs measurement of ASR memory at more streams).

## Consequences

- One output path to audit; tests run without audio. We own pacing and barge-in.
- Identity by voice makes booking self-service; spoken identifiers depend on ASR digit accuracy
  (typed entry is always offered). Urdu/Roman Urdu number tables need the native-speaker check.
- Revisit for PSTN/SIP (DTMF digit entry vs key 0), more than 4 concurrent calls, and
  own-appointment self-service by voice.

## Evidence

- Tests: `tests/voice/` (orchestrator, call flows, identity on Postgres, spoken parser 104
  cases, takeover API), `tests/safety/test_h01_c11_voice_call.py`, `tests/speech/
  test_template_resynth.py`, `apps/web/e2e-gateway/call.spec.ts` (fake microphone, TTS-generated
  functional audio only).
- Measurements: `eval/voice/results/2026-12-08/` (DEV only: 12 spike clips, one speaker, plus a
  synthetic TTS red-flag utterance; never accuracy claims). See latency-budget.md.
