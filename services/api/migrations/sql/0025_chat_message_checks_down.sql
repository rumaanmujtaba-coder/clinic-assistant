-- Reverse 0025 (dev only). Refuses if any check, new offer kind or new call event kind is recorded.
SET ROLE clinic_owner;
SET search_path = clinic, public;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM chat_message_checks)
     OR EXISTS (SELECT 1 FROM chat_offers WHERE kind IN ('intake_offer', 'appt_list',
                                                          'change_confirm'))
     OR EXISTS (SELECT 1 FROM voice_call_events WHERE kind IN ('menu_repeat', 'still_there',
                                                               'digit_hold', 'key_interrupt',
                                                               'end_of_turn_profile')) THEN
    RAISE EXCEPTION '0025 down: rows of the 0025 kinds are recorded';
  END IF;
END
$$;
DROP TABLE chat_message_checks;
ALTER TABLE chat_offers DROP CONSTRAINT chat_offers_kind_check;
ALTER TABLE chat_offers ADD CONSTRAINT chat_offers_kind_check
  CHECK (kind IN ('slots', 'intake', 'verify', 'appointment', 'drug_readback', 'confirm',
                  'cancel_confirm'));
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
