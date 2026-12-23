-- Reverse 0024 (dev only). Refuses if any row uses the new kinds or input methods.
SET ROLE clinic_owner;
SET search_path = clinic, public;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM chat_messages WHERE input_method IS NOT NULL)
     OR EXISTS (SELECT 1 FROM voice_call_events WHERE kind IN ('ptt_mode', 'typed_turn')) THEN
    RAISE EXCEPTION '0024 down: typed / key lines or new-kind events are recorded';
  END IF;
END
$$;
ALTER TABLE chat_messages DROP COLUMN input_method;
ALTER TABLE voice_call_events DROP CONSTRAINT voice_call_events_kind_check;
ALTER TABLE voice_call_events ADD CONSTRAINT voice_call_events_kind_check CHECK (kind IN (
  'call_started', 'disclosure_played', 'consent_given', 'consent_declined', 'consent_timeout',
  'language_chosen', 'staff_requested', 'barge_in', 'emergency_interrupt', 'asr_suspect',
  'tts_fallback', 'call_ended',
  'keypad_mode', 'keypad_choice', 'identity_step', 'identity_verified', 'identity_locked',
  'staff_spoken', 'asr_down',
  'turn_hold', 'turn_timeout',
  'reprompt', 'staff_hold', 'staff_key',
  'consent_early_key'));
RESET ROLE;
