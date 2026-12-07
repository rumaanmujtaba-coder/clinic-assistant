-- 0010: patient AI chat (Phase 6 part 2b, ADR 0023). Conversations, an append-only transcript,
-- append-only takeover/hand-back events (the current mode is the latest event), and the audited
-- actions on red-flag queue items (H17-C2). Every row is synthetic test data in this project.
SET ROLE clinic_owner;
SET search_path = clinic, public;

CREATE TABLE chat_conversations (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  ref           text NOT NULL UNIQUE CHECK (ref ~ '^chat:[0-9a-f]{32}$'),
  token_sha256  text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
  language      text NOT NULL CHECK (language IN ('en', 'ur')),
  -- Set once, after identity verification, to the verified session's patient; never changed.
  patient_id    uuid REFERENCES patients (id),
  created_at    timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE FUNCTION chat_patient_bind_once() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF OLD.patient_id IS NOT NULL AND NEW.patient_id IS DISTINCT FROM OLD.patient_id THEN
    RAISE EXCEPTION 'chat conversation is already bound to a patient';
  END IF;
  IF NEW.ref <> OLD.ref OR NEW.token_sha256 <> OLD.token_sha256 OR NEW.created_at <> OLD.created_at
     OR NEW.language <> OLD.language THEN
    RAISE EXCEPTION 'chat conversation identity is immutable';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER chat_conversations_bind_once BEFORE UPDATE ON chat_conversations
  FOR EACH ROW EXECUTE FUNCTION chat_patient_bind_once();
CREATE TRIGGER chat_conversations_no_delete BEFORE DELETE ON chat_conversations
  FOR EACH ROW EXECUTE FUNCTION append_only_block();

-- Human takeover / hand back. The conversation's mode is its latest event ('ai' when none).
CREATE TABLE chat_mode_events (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id uuid NOT NULL REFERENCES chat_conversations (id),
  mode            text NOT NULL CHECK (mode IN ('ai', 'human')),
  actor_id        uuid NOT NULL REFERENCES users (id),
  created_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX chat_mode_events_conv_idx ON chat_mode_events (conversation_id, id);
CREATE TRIGGER chat_mode_events_append_only BEFORE UPDATE OR DELETE ON chat_mode_events
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER chat_mode_events_no_truncate BEFORE TRUNCATE ON chat_mode_events
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

CREATE VIEW chat_conversation_mode AS
  SELECT c.id, COALESCE((SELECT e.mode FROM chat_mode_events e WHERE e.conversation_id = c.id
                         ORDER BY e.id DESC LIMIT 1), 'ai') AS mode
    FROM chat_conversations c;

-- Transcript. Patient text lives only here (never in logs, H11-C6). Assistant rows are gated
-- template renders (patient_messages holds the gate record); staff rows passed the staff checks.
CREATE TABLE chat_messages (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id  uuid NOT NULL REFERENCES chat_conversations (id),
  role             text NOT NULL CHECK (role IN ('patient', 'assistant', 'staff')),
  body_text        text NOT NULL CHECK (length(body_text) BETWEEN 1 AND 2000),
  template_key     text CHECK (template_key ~ '^[a-z0-9_.]{3,80}$'),
  patient_message_id uuid REFERENCES patient_messages (id),
  author_id        uuid REFERENCES users (id),
  created_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK (role <> 'assistant' OR (template_key IS NOT NULL AND patient_message_id IS NOT NULL)),
  CHECK (role <> 'staff' OR author_id IS NOT NULL)
);
CREATE INDEX chat_messages_conv_idx ON chat_messages (conversation_id, id);
CREATE TRIGGER chat_messages_append_only BEFORE UPDATE OR DELETE ON chat_messages
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER chat_messages_no_truncate BEFORE TRUNCATE ON chat_messages
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

-- H17-C2: a red-flag alert leaves the console banner only after one of its three actions.
-- Append-only; the escalation itself is never changed (rule 2: only a clinician resolves it).
CREATE TABLE alert_actions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  escalation_id uuid NOT NULL REFERENCES escalations (id),
  action        text NOT NULL CHECK (action IN ('take_over', 'assign_clinician', 'call_patient')),
  actor_id      uuid NOT NULL REFERENCES users (id),
  created_at    timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX alert_actions_escalation_idx ON alert_actions (escalation_id);
CREATE TRIGGER alert_actions_append_only BEFORE UPDATE OR DELETE ON alert_actions
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER alert_actions_no_truncate BEFORE TRUNCATE ON alert_actions
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

GRANT SELECT, INSERT ON chat_conversations, chat_mode_events, chat_messages, alert_actions
  TO clinic_app;
GRANT UPDATE (patient_id) ON chat_conversations TO clinic_app;
GRANT SELECT ON chat_conversation_mode TO clinic_app;

RESET ROLE;
