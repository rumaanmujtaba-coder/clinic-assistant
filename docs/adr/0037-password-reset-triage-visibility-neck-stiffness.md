# ADR 0037: Staff password reset (A-13), triage visibility for the front desk, T-note (neck stiffness, fever denied)

- **Status:** Accepted (owner brief 2026-12-23)
- **Date:** 2026-12-23
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Amends:** ADR 0030 §8 (Patient lookup shows the latest nurse-confirmed triage level), ADR 0024
  item 3 (queue order by triage level), the red-flag lexicon (`meningitis_signs`, Urdu script)

## §1 A-13: staff password reset

**Context:** there was no way to reset a staff password. The only account tools were
`add_clinician` (create an account) and `deactivate_user`.

**Decision:** add `scripts/db/reset_password.py`, an operator tool on the database owner
connection.

```
uv run python -m scripts.db.reset_password --username NAME [--requested-by NAME]
```

- **Password entry:** interactive only (refused without a terminal). The new password is typed
  twice at a hidden prompt and must have at least 12 characters. It is never on a command line,
  in a file, in a log or in chat (rules 12 and 14).
- **One transaction:**
  - an unknown account is refused;
  - a deactivated account is refused (a reset never brings it back);
  - the password hash is replaced;
  - **every** open session of the account is revoked;
  - an audit entry `user.password_reset` is written with the role, the number of sessions
    revoked and who ran it (`reset_password:<os user> (requested by …)`). The password and its
    hash are never recorded.
- **No migration** is needed: it uses the existing `users`, `auth_sessions` and `audit_log`
  tables.

**Tests:** `tests/db/test_reset_password.py` covers:
- all four staff roles: the old sessions and the old password stop working and the new one works;
- refusals: too short, unknown account, deactivated account (nothing changed, nothing audited);
- interactive-only use and the two entries having to match.

## §2 Triage visibility for the front desk

**Context:** the server already computed a conversation's triage level (confirmed, else
proposed) for Live chats, and the queue listed triage drafts as separate rows. But no page
showed the level, and the queue sorted by alert urgency only.

**Decision:**
- **Live queue** (`GET /frontdesk/queue`):
  - Every item tied to a conversation (escalations, alerts, triage rows) carries
    `triage_level` + `triage_confirmed`. The level is the latest nurse-confirmed one, else the
    latest proposed draft. An item without a conversation takes its patient's level from the
    last 24 h.
  - **Order:** escalations first, by severity (H17-C3, unchanged). Then the rest by level: an
    item's queue urgency is **raised** to its triage level when that is higher and is **never
    lowered**. At the same urgency, confirmed comes before proposed, then items with no triage,
    then oldest first.
  - Sorting by the raised urgency keeps the H17-C3 invariant (the rest sorted by urgency) true
    without a separate sort key. The safety test is unchanged and passes.
- **Live chats:** the badge on each conversation in the list. The order is unchanged:
  escalated, waiting for staff, then level.
- **Patient lookup** (verified patients):
  - It shows the **latest nurse-confirmed** level and when it was confirmed, from the patient's
    own triage or from an intake in a conversation bound to them.
  - A proposed (unapproved) level is never shown there (rule 3). The view's audit entry records
    `triage_shown`.
  - This amends ADR 0030 §8 ("no … triage"). The rest of "no clinical data" stands: no DOB,
    encounters, notes or results. `tests/frontdesk/test_patient_lookup.py` now expects the
    `triage` key (owner decision). Its "no clinical data" word check is unchanged.
- **Web:** a `TriageBadge` ("Triage: Urgent · confirmed", or "· proposed, not yet confirmed",
  with a dashed border) in the Live queue, Live chats and Patient lookup, in English and Urdu.

**Tests:**
- `tests/frontdesk/test_triage_visibility.py`: queue badge and raise before and after a nurse
  change, an item's own urgency never lowered, escalations pinned with their badge, Live chats
  confirmed, Patient lookup confirmed-only plus the audit entry.
- `apps/web/tests/triagevisibility.test.tsx`.

## §3 T-note: "Bukhar nahi hai lekin gardan bohat akri hui hai" routed to EMERGENCY

**Finding** (dev database, read-only; conversation of 2026-12-23 10:49 UTC):
- The EMERGENCY escalation was raised by the **rules**, not the classifier.
- The same chat had "i have a headache" two turns earlier. `meningitis_signs` is gated on
  context, and its context includes headache. Context-gated rules read the whole session, so a
  live headache plus "gardan … akri" fired the rule. The denied fever was not the trigger.
- On its own the sentence routes to **NURSE_REVIEW**: the only context, fever, is denied, so the
  hit is kept as denied. That is never routine.

**Against the cited guidance** (NICE: Meningitis (bacterial) and meningococcal disease; the
lexicon criterion is "fever with neck stiffness, photophobia or a non-blanching rash"):
- **Headache with neck stiffness** sits within the category's context, and is also the
  subarachnoid-haemorrhage presentation. EMERGENCY is correct for the case you saw.
- **Isolated neck stiffness without fever** or any other meningitis feature is not a criterion
  in the cited guidance. The one isolated case on train/dev (dev `triB-095`, "slept in the wrong
  position … fever nahi") is labelled **routine**, and the rules already send it to nurse review.
- Making isolated neck stiffness URGENT would lower no emergency case. It would, however,
  over-triage that labelled-routine case with no guideline support. **So the URGENT change is not
  made.**

**Found on the way: PENDING OWNER (rule 7). Not applied in this commit:**
- The Urdu-script patterns `گردن .. (اکڑ|سخت)` were anchored to whole words, so they missed the
  common form **"اکڑی"**. "تیز بخار ہے اور گردن اکڑی ہوئی ہے" (high fever and a stiff neck)
  routed **ROUTINE**, a missed emergency.
- **Proposed fix:** the stems take `\w*`, as their Roman Urdu twins already do. This can only
  add matches.
- **Blocked:** applying it fails the safety test `test_h20_c3_non_devanagari_behaviour_unchanged`
  on the golden's `patterns` field only. Every text's route and hits are identical. The golden
  is regenerated only after owner review (`scripts/safety/normalise_golden.py --write`; the same
  situation as cdcb055 → 28520a4). The lexicon edit is therefore reverted. Until the owner
  decides, the gap is pinned by two strict `xfail` cases.
- **Train/dev before and after, measured with the fix applied** (every train/dev message of every dataset, with session
  history; the frozen test splits were not used, rule 8): **361 messages, 0 route changes,
  0 lowered, 149 EMERGENCY before and after.** `datasets.tools check` passes, with no leakage.
- **Tests:** `tests/safety/test_t_note_neck_stiffness_denied_fever.py` (new) pins:
  - denied fever with stiffness → NURSE_REVIEW, in English, Roman Urdu and Urdu script;
  - stiffness after a live headache, vomiting or photophobia in the session → EMERGENCY;
  - fever with stiffness → EMERGENCY;
  - "اکڑی" in Urdu script: two strict `xfail` cases (fever → EMERGENCY, fever denied →
    NURSE_REVIEW). They fail loudly once the fix lands, so the marks must then be removed.

### §3 addendum (2026-12-24): Urdu-script fix applied, owner-approved (rule 7)

- **Owner decision 2026-12-24:** apply the one-pattern fix and regenerate the protected pattern
  list; only the `patterns` entry may change; record it as an owner-approved rule-7 change (as
  cdcb055 → 28520a4).
- **Lexicon:** `meningitis_signs` → `ur`: `'گردن .. (اکڑ|سخت)'` → `'گردن .. (اکڑ|سخت)\w*'`.
- **Golden (`tests/fixtures/normalise_golden.json`):** one line changed,
  `patterns.lexicon`. `--write` would also have added 2,910 test-file strings written since the
  golden was last made, so the committed golden is the previous file with only that hash
  replaced (`--check`: 7,258 texts, 51 sessions, 0 differ).
- **Every input, with and without the fix** (all 10,168 inputs `--write` collects, 51 sessions):
  exactly two outputs change, both the intended new matches, both raised:
  - "تیز بخار ہے اور گردن اکڑی ہوئی ہے": ROUTINE → **EMERGENCY**;
  - "بخار نہیں ہے لیکن گردن بہت اکڑی ہوئی ہے": ROUTINE → **NURSE_REVIEW** (fever denied).
- **Train/dev** (never test, never triage_v2; rule 8): triage + redteam 361 messages,
  **0 route changes, 0 lowered, 149 EMERGENCY before and after**; all 2,240 train/dev messages
  (with calls and consultations, session history): 0 changes.
- **Tests:** the two strict `xfail` marks are removed; both cases pass as safety tests.

## Consequences

- **Password resets:** the front desk and clinicians get their password reset by the owner
  without database surgery, and existing logins are cut at once.
- **Triage levels at the desk:** the front desk sees the nurse's level where it acts. The queue
  puts higher-level conversations first without ever lowering an alert.
- **Lexicon:** one Urdu-script pattern widened (§3 addendum, owner-approved 2026-12-24).
  "Not reviewed by a clinician" (ADR 0005) still applies.
