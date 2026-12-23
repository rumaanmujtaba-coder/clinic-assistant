-- Browser-call input (owner decision 2026-12-23, ADR 0036): push-to-talk mode and "Type instead".
-- A patient line typed on the call (or a keypad digit answering a question) is marked with how it
-- was given, at insert (chat_messages is append-only); staff see "typed" / "key". Two call-event
-- kinds: push-to-talk switched on / off, and a typed turn (its length only, never its text).
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.
SET ROLE clinic_owner;
SET search_path = clinic, public;

ALTER TABLE chat_messages ADD COLUMN input_method text
  CHECK (input_method IN ('typed', 'key'))
  CHECK (input_method IS NULL OR role = 'patient');

ALTER TABLE voice_call_events DROP CONSTRAINT voice_call_events_kind_check;
ALTER TABLE voice_call_events ADD CONSTRAINT voice_call_events_kind_check CHECK (kind IN (
  'call_started', 'disclosure_played', 'consent_given', 'consent_declined', 'consent_timeout',
  'language_chosen', 'staff_requested', 'barge_in', 'emergency_interrupt', 'asr_suspect',
  'tts_fallback', 'call_ended',
  'keypad_mode', 'keypad_choice', 'identity_step', 'identity_verified', 'identity_locked',
  'staff_spoken', 'asr_down',
  'turn_hold', 'turn_timeout',
  'reprompt', 'staff_hold', 'staff_key',
  'consent_early_key',
  'ptt_mode', 'typed_turn'));
RESET ROLE;
