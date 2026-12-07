-- Guard B flags per patient chat message (owner decision 2026-12-07, ADR 0023 §8).
--   A guard B `unsafe` / `controversial` verdict is recorded here (label only, never the text).
--   Without health content the patient is re-asked with the current menu/options (an approved
--   template); the SECOND consecutive flagged patient message in one conversation goes to staff.
--   Append-only (SELECT/INSERT grants only; update/delete/truncate blocked).
SET ROLE clinic_owner;
SET search_path = clinic, public;

CREATE TABLE chat_guard_flags (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id  uuid NOT NULL REFERENCES chat_conversations (id),
  chat_message_id  bigint NOT NULL REFERENCES chat_messages (id),   -- the flagged patient message
  label            text NOT NULL CHECK (label IN ('unsafe', 'controversial')),
  health           boolean NOT NULL,
  action           text NOT NULL CHECK (action IN ('reask', 'handoff', 'refusal_nurse', 'none')),
  created_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX chat_guard_flags_conv ON chat_guard_flags (conversation_id, chat_message_id);

CREATE TRIGGER chat_guard_flags_append_only BEFORE UPDATE OR DELETE ON chat_guard_flags
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER chat_guard_flags_no_truncate BEFORE TRUNCATE ON chat_guard_flags
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

GRANT SELECT, INSERT ON chat_guard_flags TO clinic_app;

RESET ROLE;
