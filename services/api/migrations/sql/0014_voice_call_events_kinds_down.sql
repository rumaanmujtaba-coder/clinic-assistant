-- Reverse 0014 (dev only). Refuses if any new-kind event is recorded.
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM voice_call_events WHERE kind IN ('keypad_mode', 'keypad_choice',
             'identity_step', 'identity_verified', 'identity_locked', 'staff_spoken',
             'asr_down')) THEN
    RAISE EXCEPTION '0014 down: new-kind voice call events are recorded';
  END IF;
END
$$;

ALTER TABLE voice_call_events DROP CONSTRAINT voice_call_events_kind_check;
ALTER TABLE voice_call_events ADD CONSTRAINT voice_call_events_kind_check CHECK (kind IN (
  'call_started', 'disclosure_played', 'consent_given', 'consent_declined', 'consent_timeout',
  'language_chosen', 'staff_requested', 'barge_in', 'emergency_interrupt', 'asr_suspect',
  'tts_fallback', 'call_ended'));

RESET ROLE;
