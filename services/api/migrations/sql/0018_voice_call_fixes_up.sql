-- 0018 voice call fixes (owner manual-testing items, 2026-12-22, ADR 0030).
--
-- 1. chat_messages.asr_suspect: an "[unclear audio]" caller line (ASR flag or the per-language
--    checks: no-speech probability, log-probability, compression, duration, energy). Recorded
--    for staff (shown greyed out), never acted on, never in the turn history, never shown to the
--    patient. Only patient lines can carry it. Append-only as the rest of the table.
-- 2. voice_call_events: 'reprompt', 'staff_hold', 'staff_key' (no dead air; keys while staff hold
--    the call).
-- 3. callback_outcomes: front desk's outcome of a callback-queue item (a staff alert): called
--    back / no answer / done. Append-only (the latest row is the item's status); each is also
--    audited by the API.
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.
SET ROLE clinic_owner;
SET search_path = clinic, public;

ALTER TABLE chat_messages ADD COLUMN asr_suspect boolean NOT NULL DEFAULT false
  CHECK (NOT asr_suspect OR role = 'patient');

ALTER TABLE voice_call_events DROP CONSTRAINT voice_call_events_kind_check;
ALTER TABLE voice_call_events ADD CONSTRAINT voice_call_events_kind_check CHECK (kind IN (
  'call_started', 'disclosure_played', 'consent_given', 'consent_declined', 'consent_timeout',
  'language_chosen', 'staff_requested', 'barge_in', 'emergency_interrupt', 'asr_suspect',
  'tts_fallback', 'call_ended',
  'keypad_mode', 'keypad_choice', 'identity_step', 'identity_verified', 'identity_locked',
  'staff_spoken', 'asr_down',
  'turn_hold', 'turn_timeout',
  'reprompt', 'staff_hold', 'staff_key'));

CREATE TABLE callback_outcomes (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  alert_id    uuid NOT NULL REFERENCES staff_alerts (id),
  outcome     text NOT NULL CHECK (outcome IN ('called_back', 'no_answer', 'done')),
  actor_id    uuid NOT NULL REFERENCES users (id),
  created_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX callback_outcomes_alert_idx ON callback_outcomes (alert_id, created_at);
CREATE TRIGGER callback_outcomes_append_only BEFORE UPDATE OR DELETE ON callback_outcomes
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER callback_outcomes_no_truncate BEFORE TRUNCATE ON callback_outcomes
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();
GRANT SELECT, INSERT ON callback_outcomes TO clinic_app;

RESET ROLE;
