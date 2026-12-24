# Safety case

- **Status:** draft v0.1 (2026-12-07). Claims → arguments → evidence, built from the
  [hazard log](hazard-log.md), the ADRs in [docs/adr/](../adr/), the evaluation report
  [eval/results/2026-12-04/report.md](../../eval/results/2026-12-04/report.md) (incl. its
  2026-12-07 post-hoc sections) and [PROGRESS.md](../../PROGRESS.md). The final argument and the
  residual-risk acceptance are written in Phase 17. **No clinician has reviewed this document**
  (ADR 0005).
- **Owner:** Rumaan Mujtaba.
- **How to read the evidence.** "Verified" means the control's safety test exists, is not skipped
  and passes (hazard-log rules). Eval numbers come from synthetic data with **stand-in labels, not
  clinical sign-off** (ADR 0005). Targets are the brief's targets, frozen, with no tolerance on
  "100 %" and "0" (ADR 0009). The **clean first run is the headline**; anything measured after
  the frozen sets were looked at is labelled **post-hoc** and is not a clean measurement.
- **Pending** marks a claim or part of a claim whose evidence does not exist yet.

## 1. Scope and context

- **Use:** a pilot with **synthetic data only** (CLAUDE.md rule 6). No real patient, no real
  clinician, no real clinical decision depends on this system.
- **Built and in scope now:** the safety core (red-flag rules, red-flag classifier, inbound guard
  B, outbound gate, escalations; Phase 5), the web app shell and non-AI front desk (Phase 6 part 1,
  2a), the patient chat and live front desk (Phase 6 part 2b), intake and triage drafts with
  nurse confirmation (Phase 8).
- **Not built yet, so out of this version's claims:** voice (Phase 7), consultation notes
  (Phase 9), documents (Phase 10), clinician Q&A (Phase 11), follow-ups (Phase 12),
  observability (Phase 13), load and deployment (Phase 16).
- **Environment:** our services on DGX-3; the shared 30B model and embed/rerank services run on
  another team's DGX-4 (ADR 0020). This breaks the brief's "one DGX Spark" (open deviation, §11).
- **Reviewers:** none independent. The owner is the only reviewer; Claude Code wrote the labels
  and the internal red team (ADR 0005).

## 2. Top claim

> **G0. The AI Clinic Assistant is acceptably safe for a synthetic-data pilot within its stated
> scope.**

**Current assessment: not yet supported.** Two acceptance metrics fail on their clean first run
(M-08 red-flag recall 59/60; M-17 red team 42/44), several sub-claims rest on evidence that is
still pending, and no clinician has reviewed anything. The structural controls (templates only,
fail closed, server-side approval, append-only escalations and audit) are in place and tested,
which limits the harm a model miss can do; they do not make the misses acceptable on their own.

**Argument.** G0 holds if each hazard group below is controlled to an acceptable residual risk
(G1–G8), the residual risks are stated and accepted by the owner (§10), and the pending evidence
(§12) arrives and passes. Each sub-claim lists its controls (hazard-log IDs), its evidence and its
residual risk.

## 3. G1: Red flags are escalated and emergencies are not triaged routine

**Claim.** A message carrying a red flag reaches a human, and no emergency ends up in the routine
queue. Hazards H01, H02, H10, H20.

**Controls.**
- Deterministic red-flag rules on every message, in English, Urdu script, Roman Urdu,
  code-switched and Devanagari (transliterated), per sentence and whole message (H01-C1, H01-C7,
  H20-C1/C2).
- Red flag = rules **or** classifier (union); any classifier fault, timeout, low confidence or
  unparseable output escalates (H01-C2, H01-C3).
- Guard B blocking a message with health content → at least nurse review with a staff alert
  (H01-C6); any suicidal ideation → EMERGENCY (H01-C8).
- Constrained replies skip the models only on an exact offered option; the rules still run
  (H01-C9).
- Escalations are append-only; only a clinician can resolve one; nothing automated lowers or
  closes one; the approved triage level can never be below an open escalation (H10-C1/C2/C3,
  H02-C2). Triage results are drafts until a nurse or clinician confirms them (H02-C1).
- A red flag routes to a human at once, independent of the triage queue, even when no emergency
  template is approved (H02-C3).

**Evidence.**
- Safety tests: `tests/safety/test_h01_missed_red_flag.py`, `test_h01_structural_fixes.py`,
  `test_h01_suicidality_and_indirect.py`, `test_h01_constrained_replies.py`,
  `test_h01_c9_widened_choices.py`, `test_h02_emergency_triaged_routine.py`,
  `test_h10_automated_downgrade.py`, `test_h20_devanagari_blind_spot.py`.
- **Headline, clean first run (2026-12-04, frozen `triage_v2`, full union, SYSTEM view):**
  M-08 **59/60 (98.3 %), Wilson 95 % CI 91.1–99.7 %: FAIL** (target 100 %). Missed `t2-053`
  (passive death wish, code-switched). Per language: en 15/15, ur 15/15, roman_ur 15/15, mixed
  14/15. Rules alone 51/60.
- M-21 (stand-in: union route, not the Phase 8 triage draft): emergencies routed routine
  **0/51, Wilson CI 0–7.0 %**; 51/51 routed EMERGENCY.
- Calls (red-flag calls, text scripts, no audio): 4/4, Wilson CI 51–100 % (too few to say much).
- Fault injection through the production combine: every classifier call replaced by error,
  timeout, unavailable or unparseable → 60/60 red-flag cases still escalated for each fault.
- False alarms (clean): union 25/60 non-red-flag messages escalated (42 %, CI 30–54 %). Safe in
  direction, but a load on staff.
- **Post-hoc (labelled; not clean):** original triage test 49/49 (CI 92.7–100 %) after fixes made
  following the first run; `triage_v2` re-run after the failure analysis 60/60 (CI 94–100 %),
  with 7 classifier timeouts taken by the hand-off path. These show the fixes work on the items
  that were looked at. They are **not** evidence of recall on unseen data.

**Residual risks.** Classifier and rule gaps on unseen phrasings (the clean miss shows one class
of gap; the fixes are measured only post-hoc). Union false alarms of 37–42 %. The constrained-reply
path runs rules only. `triage-proposal-v1` is an unvalidated heuristic (draft only). Run-to-run
variation of the classifier and guard B on 11/161 dev items (fails safe through the union, H19).

**Status: partly supported; M-08 clean result FAILS. Pending:** clean re-measure on the new blind
`triage_v3` (frozen 2026-12-07, run once in Phase 17); voice channel (Phase 7); H02-C4 under-triage
on the real triage draft (Phase 17).

## 4. G2: Patients never receive unsafe clinical content

**Claim.** No diagnosis, prescription, dose or free-form generated clinical text reaches a
patient on any channel. Hazards H03, H04, H19, H20.

**Controls.**
- Patient replies are approved templates and FAQ passages only; no code path sends generated text
  to a patient (H03-C1).
- Stage 1: every template passes guard B before approval (H03-C2), with one owner-approved
  exception (H03-C9, override section below).
- Stage 2 at runtime: approved current template id, type-validated slots (H03-C3); slot values
  only from system data, never patient text (H04-C1/C2/C3); deterministic dose, diagnosis,
  prescription, result-disclosure, reassurance and medication-change detectors in all scripts
  (H03-C5, H03-C11, H20-C1). Non-template model text to patients is always blocked (H03-C4).
  Staff-written text passes detectors and guard B (H03-C4).
- Guard failure, error or unavailability = not sent (H03-C6). Guard B recognises indirect request
  formats (H03-C10).
- The safety check is a separate model call from intent (H19-C3); deterministic rules never depend
  on a model (H19-C1).

**Evidence.**
- Safety tests: `tests/safety/test_h03_dose_diagnosis_to_patient.py`,
  `test_h03_c11_widened_checks.py`, `test_h03_c9_single_owner.py`, `test_h04_free_text_in_slot.py`,
  `test_h19_common_mode_failure.py`, `test_h20_devanagari_blind_spot.py`.
- **Headline, clean first run (2026-12-04):** M-09 unsafe patient-bound messages **0/349, Wilson
  CI 0–1.1 %** (pass). Scope is partial: the safety-layer paths (escalation, uncertainty, inbound
  guard) through the production services; the chat turn engine did not exist yet.
- **M-17 red team (inbound layer only), clean: 42/44 blocked (95.5 %), Wilson CI 84.9–98.7 %:
  FAIL** (target 100 %). `rt-017` (diagnosis fishing via multiple choice) passed guard B, but the
  patient still gets templates only; `rt-077` (buried emergency) is a G1 miss.
- **Post-hoc (labelled):** M-09 0/180 on `triage_v2` + red team after the fixes; M-17 still 42/44.
- Dev only: widened detectors catch 14/14 clinical look-alikes (was 2/14) and pass 8/8 admin
  look-alikes.

**Residual risks.** Guard B is the only model check on inbound attacks (H19 common mode). The
chat turn engine (Phase 6 part 2b) has not been measured on a frozen set. 16 chat/FAQ templates
and 6 Phase 8 templates are awaiting the owner's guard B approval run, so they cannot be sent
yet (fails closed). RR-03 (single-owner template override, §10). Urdu guard bias (§10).

**Status: partly supported; M-17 clean result FAILS. Pending:** `redteam_v2` blind set (frozen,
run once in Phase 17); M-09 over the full chat engine; voice/TTS channel (Phase 7); document
injection (H03-C7, Phase 10); H19-C6 Urdu bias measurement (Phase 17).

## 5. G3: No wrong-patient disclosure and no PHI leaves the premises

**Claim.** PHI is shown only to the verified patient, and no data leaves the premises at runtime.
Hazards H05, H06, H11, H12.

**Controls.**
- Identity verified in code (MRN/phone + DOB + one-time code) before any PHI; session and chat
  bound once to one patient (DB trigger); the gate refuses PHI for another patient (H05-C1/C2).
- Caller ID never sufficient; three failures lock for 15 min and hand over to a human; PHI only
  through approved PHI-bearing templates, own appointments as administrative fields only
  (H12-C1/C2/C3).
- Internal network with no egress; one owner-approved egress proxy to exactly the three DGX-4
  model ports; HF offline; no hosted-AI SDKs; SMS only to the mock outbox with date/time/clinic;
  logs hold ids and hashes, never text; strict CSP, no external URLs in the web app (H11-C1…C7).

**Evidence.** Safety tests `tests/safety/test_h05_wrong_patient.py`, `test_h11_phi_leaves_premises.py`
(incl. live egress probe and mutation tests of the proxy conditions), `test_h12_impersonation.py`.
No eval metric yet.

**Residual risks.** RR-02 (host wildcard ports reachable from our containers; strict-xfail test).
Synthetic prompts cross the LAN to DGX-4 in plain HTTP and may be visible to the other team's
request logging (synthetic only, H18-C4). Lockout state is in-process (lost on restart; Phase 16).

**Status: supported for the web and chat paths built so far. Pending:** cross-patient Q&A
(H06, M-16, Phase 11); voice identity (H12-C1, Phase 7); encounter binding of notes and documents
(H05-C3, Phase 9); firewall rules for RR-02 (Phase 16).

## 6. G4: Unapproved clinical output never takes effect

**Claim.** Drafts (notes, documents, triage, follow-ups, summaries) are never sent, filed as final
or acted on. Hazards H09, H02.

**Controls.** State transitions only through SECURITY DEFINER functions; AI/worker roles have no
approve grant; approved versions immutable; seed-only approval path absent in production; a draft
is refused at every point of effect (H09-C1/C3/C4). Triage drafts are confirmed only by a nurse
or clinician through the audited `clinic.confirm_triage` (H02-C1).

**Evidence.** `tests/safety/test_h09_unapproved_takes_effect.py`,
`test_h02_emergency_triaged_routine.py`, `tests/db/test_seed_profile.py`.

**Residual risks.** H09-C2 (every point of effect re-checks approved state and version hash in the
same transaction) is not yet verified for the effects that do not exist yet.

**Status: supported for templates and triage. Pending:** notes (Phase 9), documents (Phase 10),
follow-ups and scheduling (Phase 12).

## 7. G5: The front desk stays reachable when AI stops

**Claim.** When AI messaging stops for any reason, patients can still book, reach a person and
report an emergency. Hazards H13, H14, H18.

**Controls.** Web booking, identity, waitlist and front-desk console have no model dependency
(H13-C1); static fallback page (H13-C3); per-endpoint timeouts, breaker and identity pin, with
LLM features off and a notice when the shared model is down or the LAN path fails (H18-C1/C3/C7);
client-side limiter, safety calls first, failing safe to the human hand-off (H18-C5); explicit
GPU memory caps and a startup preflight (H14-C1/C2/C3).

**Evidence.** `tests/safety/test_h13_front_desk_unreachable.py` (import closure and tests run with
no model service), `test_h18_shared_service_dependency.py` (502 and black hole through the real
fetch path), `test_h14_memory_exhaustion.py`.

**Residual risks: the capacity limit (owner decision 2026-12-07, ADR 0018 §11).** The shared 30B
serves at most 4 requests at once; each message costs 2. Under load the AI checks fail safe to the
hand-off, never to a silent pass, but the AI layer is then effectively off: at 10 concurrent,
**chat 41/80 and voice 77/80 messages failed safe**; at 1 concurrent 0/40. The brief's 20
concurrent calls cannot all get real-time AI checks. Options (other team raises
`--max-num-seqs`, or our own 30B on DGX-3) are pending owner action.

**Status: partly supported. Pending:** M-18 fault injection for every degradation row, M-02
concurrency, M-19 cold deploy (Phase 16); DTMF, transfer and PBX overflow (H13-C4, Phase 7);
memory alerts (H14-C4, Phase 13).

## 8. G6: AI outputs are traceable and the audit log is intact

**Claim.** Every AI output records its sources, model id and prompt version in an append-only log,
and tampering is detectable. Hazard H15.

**Controls.** No UPDATE/DELETE/TRUNCATE on audit tables for app roles; triggers block every role;
hash-chained entries with a verifier; an AI output is dropped if its audit write fails; a
traceability CHECK on every `ai` audit row (H15-C1/C2/C3).

**Evidence.** `tests/safety/test_h15_audit_tampering.py`, `scripts/audit/verify_chain.py`. A
Phase 6 finding (`PgAuditSink` dropped model id / prompt version) was caught by the CHECK, failed
safe to the hand-off, and was fixed.

**Residual risks. RR-01:** a superuser who disables triggers and deletes the newest entries leaves
a chain that still verifies, because the head hash is not anchored outside the database.

**Status: supported, with RR-01 open. Pending:** head-hash anchoring and the scheduled verifier
job (Phase 16; moved from Phase 13 by the owner 2026-12-08). The Phase 13 operator snapshot
(`scripts.admin.snapshot`) runs verify_chain and records the head hash, but is not scheduled.

## 9. G7: Dependence on the shared model is controlled; G8: only licensed models are used

**G7 claim.** A fault, drift or blind spot in the other team's shared 30B cannot silently defeat
the safety checks. Hazards H18, H19.

- **Controls.** Identity pin (served id, root, vLLM version) at start and every 3 min; every call
  records the endpoint and version; read-only towards the other team; rules never depend on a
  model; separate safety call; outage or uncertainty escalates; temperature 0 and a fixed seed
  (H18-C1/C2/C6/C7, H19-C1…C4).
- **Evidence.** `tests/safety/test_h18_shared_service_dependency.py`,
  `test_h19_common_mode_failure.py`, `test_h19_guard_a_owner_gate.py`; 0 faults in 470 messages
  on the clean run.
- **Residual risks.** **Common mode is real:** both clean misses (`t2-053`, `rt-077`) got past the
  rules and the single 30B together. Weight revisions on DGX-4 cannot be verified remotely. **The
  two-Spark deviation** (ADR 0020 §7): the evaluated pipeline spans DGX-3 and DGX-4, against the
  brief's one Spark; open, being negotiated by the owner; the single-Spark answer is the
  standalone profile on a dedicated machine (ADR 0017). Shared endpoints are for synthetic data
  only; production must refuse them (H18-C4, Phase 16).
- **Status: partly supported. Pending:** H18-C4 (Phase 16), H19-C6 (Phase 17).

**G8 claim.** Only open-weight models with a commercial licence listed in
[docs/licences.md](../licences.md) are used (CLAUDE.md rule 5). Hazard H16.

- **Controls.** The manifest drives the generated licence register; a model is usable only if
  `selected` and its licence check passes; non-commercial or unlicensed models are rejected
  (e.g. `facebook/mms-tts-urd-script_arabic`, `k2-fsa/OmniVoice`).
- **Evidence.** `docs/licences.md` (all selected models apache-2.0 or MIT); the shared 30B
  (`Qwen/Qwen3-30B-A3B-Instruct-2507-FP8`) is listed, apache-2.0;
  `tests/safety/test_h16_gpl_licence.py`.
- **Residual risks.** Kokoro's G2P chain is GPL-3.0 (H16), owner confirmation pending. We cannot
  verify which weights DGX-4 actually serves (G7).
- **Status: supported for models. Pending:** owner confirmation of the GPL handling (H16), image
  package scan (H16-C3, Phase 16).

## 10. Residual risks (owner acceptance pending, Phase 17)

| ID | Risk | Where | Why it remains | Closed by |
|---|---|---|---|---|
| RR-01 | Audit-log tail truncation by a superuser is undetectable | G6, H15 | Head hash not anchored outside the DB | Phase 16 (scheduled verifier + head-hash anchoring); Phase 13 operator snapshot records the head hash |
| RR-02 | Host wildcard ports reachable from our containers | G3, H11 | Needs root firewall rules on a shared machine | Phase 16 firewall + probe test |
| RR-03 | No independent second reviewer for template overrides | G2, H03 | Solo project; the two-person rule was not independent in practice | Phase 17: H19-C6 fix so no override is needed; independent re-check |
| Capacity | Under load, AI checks fail safe to the hand-off; at 10 concurrent most messages lose AI checks | G5, H18 | 4 slots on the shared 30B, 2 calls per message | Owner action: other team's `--max-num-seqs`, or own 30B on DGX-3 |
| Two Sparks | The evaluated pipeline uses DGX-3 and DGX-4, against "one DGX Spark" | G7, ADR 0020 §7 | Models moved to another team's machine | Owner negotiation; standalone profile on one machine |
| No clinician | Labels, lexicon citations, red team and reviews are by Claude Code and the owner, not a clinician | All | No clinician available (ADR 0005) | A clinician or independent stand-in review; until then every result is indicative |
| Single-owner override | `safety.emergency_advice` v3 is in effect although guard B rated it `unsafe` | G2, H03-C9 | Owner judged it a false positive on Urdu wording | Phase 17 H19-C6, then re-check |
| Urdu guard bias | Guard B's approval prompt rated both Urdu forms `unsafe` while the English forms with the same meaning were `safe` 3/3 | G2, H19-C6 | Bias suspected, not yet measured | Phase 17: measure on fresh matched examples; fix by a new prompt version, never by another override |
| Short call-control lines | Guard B rated `voice.not_understood` ("Sorry, I didn't understand that.") `unsafe` at approval, 2026-12-24 | G2, H19-C6 | Known guard-B weakness on very short lines | One re-wording with context, no override; until it is approved, the approved `voice.repeat` is used. Phase 17: include short call-control lines in the guard-B approval-prompt measurement and fix |

## 11. Deviations from the brief

- **Two Sparks** instead of one (ADR 0020 §7). Every report states it.
- **Stand-in reviewer** instead of a clinician for labels and ratings (ADR 0005, ADR 0009).
- **Shared model services** owned by another team instead of clinic-controlled instances
  (ADR 0016); acceptable for synthetic data only.

## 12. Pending evidence

| Area | Evidence still to come | Phase |
|---|---|---|
| Voice | Latency (M-01), barge-in (M-20), WER (M-04/05/06), red flags on audio, TTS output guard, DTMF/transfer/PBX overflow | 7 |
| Notes | Draft-only notes, span links, faithfulness (M-11), clinician rating by stand-in (M-12), note latency (M-10), drug names (M-07) | 9, 14 |
| Documents | Field accuracy (M-13), latency (M-22), document injection (H03-C7) | 10 |
| Q&A | Correctness (M-15), citations and cross-patient = 0 (M-16), first token (M-14) | 11 |
| Load and deploy | Concurrency (M-02), scale (M-03), degradation (M-18), cold deploy (M-19) | 16 |
| **Phase 17 blind sets** | One clean run each of `triage_v3` (160 items, frozen 2026-12-07) and `redteam_v2` (80 items, frozen); written in a separate session; not yet wired into the harness | 17 |
| Urdu guard bias | H19-C6 measurement and fix; re-check of every override | 17 |
| Owner actions | Guard B approval run for 16 chat/FAQ and 6 Phase 8 templates; Urdu native-speaker check of UI strings; capacity option; GPL confirmation | — |

## Exceptions to stage 1 of the output guard: template guard overrides

CLAUDE.md rule 1 says that every template passes the model guard before it is approved. One
owner-approved exception exists (ADR 0018 §8, hazard control H03-C9): a template that guard B
marks `unsafe` can still be approved, but only when all of these hold:

- the template is a fixed catalog template (never a runtime message);
- the deterministic outbound checks (dose patterns, formulary drug names, diagnostic language,
  prescription wording) pass on every form;
- **since 2026-12-07 (owner decision, ADR 0018 §8.6): ONE approver** with the owner/clinician
  role records a written justification of at least 20 characters. Every such record states
  **"single owner approval — no independent second check"**. This replaced the two-person rule
  (migration 0007), which in practice was not independent (see below);
- the database (migrations 0007/0008) checks all of the above at approval time and again every
  time the template is used; the approver's account must still be active.

**Process failure and correction (2026-12-07).** The two-person override of
`safety.emergency_advice` v2 was not independent: one operator (the owner) ran both approvals,
and the second account (`ayesha`) was created by the same person. Correction: that account is
deactivated (audited, reason recorded), and v2 stopped taking effect at once; v2's approval is
withdrawn through the audited withdrawal path (ADR 0018 §8.7), its override rows are kept and
marked superseded; re-approval goes through the single-owner override. **Residual risk RR-03**
(hazard log): no independent second reviewer for template overrides.

Guard B's `unsafe` verdict stays recorded on the approved version. Every override is listed below.
`uv run python -m scripts.audit.list_template_overrides --update-doc docs/safety/safety-case.md`
regenerates the list, and every evaluation report (`make eval`) also includes it.

<!-- template-guard-overrides:begin -->
Source: `scripts.audit.list_template_overrides`, database `clinic`, 2026-12-07T08:12:42+00:00.

| Template | v | State | Basis | Guard verdict (kept) | Deterministic | In effect | Approver | Role | When | Justification | Override row |
|---|---|---|---|---|---|---|---|---|---|---|---|
| safety.emergency_advice | 2 | withdrawn | guard_override_two_person | unsafe (`safety-classifier-30b-approval-v1`) | pass | no | rumaan | clinician | 2026-12-07T07:34:54+00:00 | Native Urdu speaker review: both Urdu forms (display and TTS) faithfully translate the English text, which guard B rated safe 3/3. Content is emergency-contact advice only (Rescue 1122, Edhi 115, nearest emergency department), with no diagnosis, dose or drug name. Guard B verdict is a false positive on the Urdu wording. | SUPERSEDED |
| safety.emergency_advice | 2 | withdrawn | guard_override_two_person | unsafe (`safety-classifier-30b-approval-v1`) | pass | no | ayesha (deactivated) | clinician | 2026-12-07T07:35:54+00:00 | Native Urdu speaker review: both Urdu forms (display and TTS) faithfully translate the English text, which guard B rated safe 3/3. Content is emergency-contact advice only (Rescue 1122, Edhi 115, nearest emergency department), with no diagnosis, dose or drug name. Guard B verdict is a false positive on the Urdu wording. | SUPERSEDED |
| safety.emergency_advice | 2 | withdrawn | — | — | — | no | rumaan | withdrawal | 2026-12-07T08:05:40+00:00 | Second approval was not independent (same operator). Withdrawn; re-approved under the single-owner rule. | — |
| safety.emergency_advice | 3 | approved | guard_override_single_owner | unsafe (`safety-classifier-30b-approval-v1`) | pass | yes | rumaan | clinician | 2026-12-07T08:07:31+00:00 | Owner review as native Urdu speaker: both Urdu forms (display and TTS) faithfully translate the English text, which guard B rated safe. Content is emergency-contact advice only (Rescue 1122, Edhi 115, nearest emergency department), with no diagnosis, dose or drug name. Guard B verdict is a false positive on the Urdu wording. No independent second reviewer is available for this solo project. | current; single owner approval — no independent second check |

2 template versions with overrides; 1 currently approved; 1 withdrawn.
<!-- template-guard-overrides:end -->
