-- Call / chat parity (owner 2026-12-22, ADR 0032).
-- 1. voice booking reads the chosen time back before booking, and an appointment before
--    cancelling: two more constrained offers (answer 1 / yes, 2 / no).
-- 2. V-1: a consent key or "yes" before the consent question was heard is recorded (and never
--    counted as consent).
SET ROLE clinic_owner;
SET search_path = clinic, public;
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
  'consent_early_key'));
RESET ROLE;
