-- C-f (owner chat test 2026-12-23, ADR 0038 §5): which safety checks ran on each patient message,
-- for the staff "checks ran" line in Live chats. The audit log keeps the full traceable record
-- (rule 4), but the backend role may only INSERT into it (H15-C1), so staff read this table.
-- Codes only (never message text, symptom phrases or identifiers, H11-C6); append-only.
SET ROLE clinic_owner;
SET search_path = clinic, public;
CREATE TABLE chat_message_checks (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id uuid NOT NULL REFERENCES chat_conversations (id),
  chat_message_id bigint NOT NULL REFERENCES chat_messages (id),   -- the patient message checked
  check_kind      text NOT NULL CHECK (check_kind IN ('rules', 'classifier', 'guard_b',
                                                      'models_skipped')),
  -- what the model was shown: the message, a button's fixed text, the message with identity
  -- details replaced (C-a); 'none' for the rules
  model_input     text NOT NULL CHECK (model_input IN ('message', 'option_text',
                                                       'fixed_text', 'redacted', 'none')),
  outcome         text NOT NULL CHECK (outcome ~ '^[a-z_]{1,40}$'),  -- route / label / reason code
  status          text CHECK (status IS NULL OR status ~ '^[a-z_]{1,40}$'),
  category        text CHECK (category IS NULL OR category ~ '^[a-z_]{1,60}$'),
  model_id        text CHECK (model_id IS NULL OR length(model_id) <= 200),
  prompt_version  text CHECK (prompt_version IS NULL OR length(prompt_version) <= 100),
  created_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX chat_message_checks_conv ON chat_message_checks (conversation_id, chat_message_id);
CREATE TRIGGER chat_message_checks_append_only BEFORE UPDATE OR DELETE ON chat_message_checks
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER chat_message_checks_no_truncate BEFORE TRUNCATE ON chat_message_checks
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();
GRANT SELECT, INSERT ON chat_message_checks TO clinic_app;

-- C-c (ADR 0038 §3): the intake is offered (yes / no) before it starts. U-1 (ADR 0038 §6): the
-- caller's / patient's upcoming appointments listed to choose from, and the read-back before a
-- change.
ALTER TABLE chat_offers DROP CONSTRAINT chat_offers_kind_check;
ALTER TABLE chat_offers ADD CONSTRAINT chat_offers_kind_check
  CHECK (kind IN ('slots', 'intake', 'verify', 'appointment', 'drug_readback', 'confirm',
                  'cancel_confirm', 'intake_offer', 'appt_list', 'change_confirm'));
-- U-2 / U-3 / U-4 (ADR 0038 §7-9): the menu replayed on request, "are you still there?", a turn
-- held open in the middle of a digit sequence, a key that stopped our playback.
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
  'ptt_mode', 'typed_turn',
  'menu_repeat', 'still_there', 'digit_hold', 'key_interrupt', 'end_of_turn_profile'));
RESET ROLE;
