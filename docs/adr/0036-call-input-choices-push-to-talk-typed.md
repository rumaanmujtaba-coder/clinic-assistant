# ADR 0036: Call input: choices survive a re-ask (R-1, R-2), keyboard digits, push-to-talk, "Type instead"

- **Status:** Accepted (owner call test 2026-12-23, PRIORITY 1 regression)
- **Date:** 2026-12-23
- **Deciders:** Rumaan Mujtaba (owner); implemented by Claude Code
- **Builds on:** ADR 0026 (browser call), ADR 0030 (barge-in, protected messages), ADR 0032 (booking by call, V-2 menu keys, V-3 unclear audio), ADR 0033
  (V-6 / V-7). Nothing in them is undone.

## Context

On 2026-12-23 at 16:28–16:45 PKT the owner made three calls (`8b2701c0…`, `7f050930…`,
`954a0cce…`; all English). The dev DB was read read-only (messages, call events, offers).

- **R-1:** after "Friday with a skin doctor" and identity, the three times were read out.
  - "اوپشن ون", "اپشن وان", "one" and "ون" were each flagged `short_fragment` and answered
    "Sorry, I did not catch that".
  - Key "1" then started a NEW booking with no day or specialty (Wednesday times).
  - "the first one." re-listed the times.
  - "first one" fell back to the main menu.
- **R-2:** "change" ("چینج") and "cancel" ("کیمسل") were flagged `short_fragment`. Key "2"
  then read the appointment again instead of cancelling.
- Keys worked whenever they came straight after the question ("3" → read-back; "2" → cancel
  read-back).

## Causes (confirmed in the code and the rows)

1. **The pending question was lost.** `_current_offer()` takes the offer attached to the LAST
   assistant message. "Sorry, I did not catch that" (`voice.repeat`) is a new assistant
   message with no offer. So after it, a key or a spoken answer no longer answered the question
   on the line, and keys fell through to the V-2 menu keys (1 = book, 2 = my appointment). The
   idle re-prompt sends the same message, so a silent pause had the same effect.
2. **Expected short answers were treated as noise.** V-3's `short_fragment` rule accepted a
   short reply only if it was in a fixed list. The list had no bare number words, no
   "option one", and none of the Urdu-script spellings Whisper produces for English words on a
   call ("ون", "چینج", "کیمسل").
3. **The choice grammar was too narrow for calls.** The chat matcher deliberately refuses bare
   number words, because Roman Urdu "do" also means "give". It also had no "the first one",
   which is the example our own prompt gives.

V-7 (call language) and the restart were not involved: the language stayed `en`, and the
calls came after the restart. V-6 barge-in was not involved either: no `barge_grace` reason
appears on these finals.

## Decision

- **§1 The question survives a re-ask.** On calls, `_current_offer()` skips `voice.repeat`
  messages. The offer of the last real question stays pending through any number of "did not
  catch that" prompts and idle re-prompts.
  - Any other assistant message still ends the question, exactly as before: a new question,
    the menu, the keypad menu or an emergency.
  - Keys (active call and keypad mode) and spoken answers both use this offer.
- **§2 The call grammar** (`services/voice/choices.py`, calls only, only while a question is
  pending). The whole reply must be:

  ```
  [the] [option | number | آپشن | اوپشن | نمبر] <n> [one | wala | والا] [please | ji | جی]
  ```

  - `<n>` is a digit (Latin, Urdu or Devanagari), a number word (one / ek / ایک / ون / ٹو /
    تھری …) or an ordinal (first / pehla / پہلا …).
  - `n` must be one of the options offered.
  - It is never a substring match: "one of my children is ill" stays free text, and
    "no two" is not a choice.
  - Change / cancel accept their Urdu-script and Roman Urdu forms (چینج, تبدیل کریں, کینسل,
    کیمسل, منسوخ, cancel karein …).
  - Read-backs also accept یس / اوکے and doubled words.
  - Chat is unchanged.
- **§3 An expected answer is not noise.** When a final's ONLY failing check is `short_fragment`
  and the text answers the pending question (`VoiceBrain.expects`), it is accepted.
  - Every other check stays: low confidence, no speech, hallucination phrases, repetitive,
    too short or quiet, over protected audio, and the barge-in grace window.
  - The red-flag rules run on every final either way.
  - With no question pending, a short fragment stays unclear (V-3 unchanged).

## Consequences

- A caller can always answer the question on the line, by key or by voice, after any number
  of re-asks.
- **Residual risk: a stale question.** A question stays pending until something else is said,
  so a caller who is silent for a long time and then presses 1 still answers it. That is the
  expected behaviour; the idle prompts repeat the question's instructions.
- **Not changed:** forcing the ASR language per call (ADR 0033 §4) stays an owner decision.
  Whisper's Urdu-script spelling of English words is now handled by §2 instead.

## Evidence

- `tests/voice/test_r1_r2_call_choices.py`:
  - booking, change and cancel walked at state-machine level, by voice and by key, in English
    and Urdu, with "did not catch that" before every answer;
  - keypad mode;
  - free text is never a choice;
  - `expects` holds only while a question is pending;
  - the orchestrator lifts `short_fragment` only for an expected answer, never a
    low-confidence or no-speech one.
- **Mutation checks:**
  - without §1: 10 of 16 fail;
  - without the §2 slot grammar: 4 of 16 fail.
- Existing voice and safety tests (V-1..V-7, H01-C10, H12-C4) are unchanged and pass.

## Addendum A: keyboard digits, push-to-talk and "Type instead" (owner decision 2026-12-23)

### Keyboard digits (part of R-1)

- **Cause:** the /call page had no keyboard handler. A key typed on the keyboard never reached
  the server; only the on-screen buttons did.
- **Fix:** 0–9 on the keyboard (including the numpad and Urdu / Arabic-Indic digits) now send
  the same `key` message as the on-screen keypad, in every call state. Nothing is sent while
  the caller is typing in a text box.
- **Server side:** it already answered every digit in every state. A test now walks digits
  1–9 then 0 through CONSENT, ACTIVE, KEYPAD, DECLINED, TRANSFERRED and STAFF.
- **Found and fixed on the way:** React reused the "Start call" button as "Hang up", so focus
  stayed on it and Space or Enter after starting a call hung up. The two are now separate
  elements.
- **Tightened:** the server's key check accepted an empty digit; it now requires exactly one
  digit.

### Push-to-talk (optional; hands-free stays the default)

- **Turning it on:** a checkbox on /call (`{"type": "ptt", "mode": true}`), audited as call
  event `ptt_mode`.
- **Microphone:** frames are sent only while the caller holds Space or the "Hold to talk"
  button. The server drops frames outside the hold as well (`accepts_audio`).
- **Press** (`{"type": "ptt", "down": true}`): an immediate barge-in. The V-6 echo grace window
  does not apply, because a press is deliberate.
  - **Deviation from the brief ("stops any assistant playback"):** a **protected** message
    (emergency advice, urgent-review notice, the consent disclosure) is still not cut, exactly as
    with hands-free speech (ADR 0030 item 4, V-1). Speech over it is "[unclear audio]", and the
    rules still run on it. Key 0 reaches staff at any time.
- **Release:** ends the turn. The voice service feeds the ASR the language's end-of-turn
  silence plus 160 ms of zero frames, and the ASR's own frame-counting endpointer closes the
  utterance. The clinic-asr image and its stream protocol are unchanged.
- **Same rules as hands-free:** push-to-talk speech goes through the same partials and finals.
  The red-flag rules run on every partial and final, the classifier and guard B run as before,
  and the V-3 noise checks still apply.
- **Never stuck:** a lost window focus or pointer releases the hold.

### "Type instead" (browser call only)

- **Where:** a text box on /call, labelled as a browser-call feature (a real phone line has only
  keypad tones).
- **Message:** `{"type": "text", "value": ...}`. The text is trimmed and capped at 300
  characters.
- **Pipeline:** the text joins the finals queue, so turns stay in order, and takes the same
  route as a clear spoken final:
  - the staff word goes to staff (method `typed`);
  - consent words follow V-1 (not consent before the question was heard);
  - then the keypad request, language switch, identity steps and the full turn (red-flag
    rules ∪ classifier, inbound guard, intent, constrained answers such as "1", "change",
    "cancel" and "ji haan").
- **No audio checks:** the audio-quality checks do not apply, because there is no audio.
- **Not accepted when:** before consent, after a decline, or with the AI down
  (`listening_to_asr`). The keypad and front-desk paths stay.
- **Stored:** the patient line is stored with `input_method = 'typed'`. A keypad digit answering
  a question is stored as `'key'`.
  - Migration 0024 adds the column. It is append-only and set at insert, with CHECKs: patient
    lines only, closed set.
  - Staff see "typed on the call" / "keypad" under the line (Conversations, Escalations).
  - The caller sees their own typed lines on /call (their own words, not generated content).
- **Audited:** call event `typed_turn` records the length and state, never the text (H11-C6).
- **Not a model output:** typed text is patient input. Every reply is still a gate-passed
  template (rule 1).

### Tests

- `tests/voice/test_ptt_typed_call.py`:
  - push-to-talk: hands-free default, microphone ignored outside the hold, press cuts at once
    even in the grace window, emergency advice never cut, English and Urdu, release silence;
  - typed turns: pipeline and marking, short answers never unclear, staff and consent rules,
    ignored after a decline;
  - every digit in every state;
  - VoiceBrain: the typed line is stored and shown to staff, a typed emergency escalates
    (English and Urdu), and the column CHECKs hold.
- `apps/web/tests/call.test.tsx`: keyboard digit mapping, push-to-talk frames, hold and release,
  typed text, the page's keyboard, Space and the hold button, and the focus fix.
