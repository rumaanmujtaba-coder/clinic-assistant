# Call / chat parity (owner decision 2026-12-22; ADR 0032)

Calls use the **same engine** as chat (`VoiceBrain` is `ChatEngine` on the voice channel). They
have the same rules ∪ classifier, guard B, intent, offers, intake, latch, escalation routes and
outbound gate. Only what is said and how answers arrive (speech, keys) is adapted.

**Status:**

- **done:** works on calls as in chat;
- **partial:** works, with the stated difference;
- **not possible:** not on voice, for the stated reason.

## Capabilities

| # | Chat capability | Call equivalent | Status |
|---|---|---|---|
| 1 | Welcome + AI disclosure | `voice.disclosure` EN then UR; explicit consent (key 1/2 or closed "yes"/"ji haan" **after the question was heard**, V-1) | done |
| 2 | Menu | `voice.menu`; keypad menu (1 book, 2 my appointment, 8 language, 0 staff) | done |
| 3 | FAQ: hours, location, fees, preparation, services | same approved `faq.*` passages, spoken (voice channel approved) | done |
| 4 | Book: free times for a day / specialty | "Book for Friday with a skin doctor / Dr …": identity first, up to 3 times read out with doctor, "next" / 9 for more | done |
| 5 | Book: doctor by name | from the clinic's provider list (full name or unique surname; ambiguous → no filter). Urdu-script names are not matched (the provider list is in Latin script) | partial |
| 6 | Book: choose a time (button) | voice ("the first one", "doosra wala", "pehla") or key 1–3 | done |
| 7 | Book: confirm and book; confirmation SMS | read-back `voice.booking_confirm` (1 / yes), then booked + `booking.confirmed_sms` + spoken confirmation | done |
| 8 | Nothing free | nothing that day → the nearest times (±7 days); nothing at all → `voice.no_slots` + callback list | done |
| 9 | Waitlist join (web booking) | not offered by voice; the front desk calls back ("no_slots" on the callback list) and can add the caller to the waitlist | partial |
| 10 | Keypad / no-AI booking (web booking is model-free) | keypad 1: identity by typed digits, 3 nearest times by key, 9 more, 1 confirm. No model (`key_noai`). Day and specialty cannot be chosen by key (would need long menus) | partial |
| 11 | Identity (MRN / phone + DOB + code) | same verifier; spoken or typed; identifiers never stored or sent to a model | done |
| 12 | My appointments (list) | the **next** appointment is read out (a spoken list of several would be long) | partial |
| 13 | Reschedule | after identity: 3 times, pick, read-back, rescheduled + `booking.rescheduled_sms` | done |
| 14 | Cancel | after identity: read back first (`voice.cancel_confirm`), 1 / yes cancels, 2 / no keeps it; `booking.cancelled_sms` | done |
| 15 | Intake / triage (onset, severity, history) | same questions and templates, answered by voice or key; the same draft triage proposal for the nurse; answers can only raise urgency (floor, H02-C2) | done |
| 16 | Emergency route: advice + staff, every message (S-1) | advice spoken (interrupts at once on a partial), call waits for staff with emergency severity; repeated emergencies advised again | done |
| 17 | Urgent route: staff alert + earliest same-day slot or "staff will call you today", then continue | same: `voice.slot_offered` (same day) → identity → read-back → book, or `chat.urgent_call_today` | done |
| 18 | Nurse review route | nurse flag, call continues normally | done |
| 19 | Constrained answers ("haan", "ji", "pehla", "doosra wala", digits) | same matcher (`flow.CHOICE_REPLIES`); keys that fit no question are menu choices, never the intent model (V-2) | done |
| 20 | Continuous monitoring (classifier + guard B on every message) | every caller turn, constrained answers as option text; exclusions: identity answers, before consent / after decline, keypad without the AI | done |
| 21 | Clinical question → staff / nurse | same hand-off and alerts | done |
| 22 | Medication refill naming a medicine | same alerts + drug-name read-back by voice (ADR 0029) | done |
| 23 | Talk to a person (STAFF / 0) | key 0 / "staff" in every state; hold messages; 30 s → keypad + callback list | done |
| 24 | While waiting for staff, the assistant still helps | clear requests handled (V-4); the request stays in the queue / callback list. Not after an emergency (call waits for staff) | done |
| 25 | Staff takeover, staff free text | staff text spoken after the deterministic checks + guard B (ADR 0026 §8); Urdu-script staff text is refused for calls (TTS needs Devanagari) | partial |
| 26 | Staff quick replies (guard B down) | spoken from the approved template audio, no runtime guard B, audited | done |
| 27 | Hand-back refused while an emergency is open | `voice.handback_blocked` | done |
| 28 | Language: follows the patient | "Urdu mein baat karein" / "English please" / key 8 at any time; digits keep the call language | done |
| 29 | Unclear input | "[unclear audio]" (V-3): never acted on, rules still run, greyed for staff, caller asked again | done |
| 30 | Screen-only UI (slot buttons, booking link, verify form) | spoken equivalents above. A link cannot be followed on a call | not possible |
| 31 | Goodbye | `chat.goodbye` | done |

Tests:

- `tests/voice/test_call_parity.py` (Postgres, flows 4–15, 19, 26, 28);
- `tests/voice/test_call_parity_orch.py` (every key × state, V-3, V-4, language);
- `tests/safety/test_v1_explicit_consent.py` (V-1);
- earlier: `tests/voice/test_brain.py`, `test_identity.py`, `test_call_fixes.py`,
  `tests/safety/test_s1_repeated_emergencies.py`, `test_h01_c11_voice_call.py`.
