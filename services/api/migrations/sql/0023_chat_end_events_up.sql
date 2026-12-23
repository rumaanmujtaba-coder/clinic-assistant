-- A-10 (owner manual test 2026-12-23, ADR 0035): the patient ends a web chat ("End chat"; the
-- page then offers "Start a new chat", a NEW conversation). One append-only row per conversation;
-- staff see the conversation as Ended (take-over and sending refused, ADR 0033 §3). Ending never
-- closes, lowers or changes an escalation (rule 2), and a later patient message is still handled.
SET ROLE clinic_owner;
SET search_path = clinic, public;
CREATE TABLE chat_end_events (
  id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id uuid NOT NULL UNIQUE REFERENCES chat_conversations (id),
  reason          text NOT NULL CHECK (reason IN ('patient_ended')),
  created_at      timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER chat_end_events_append_only BEFORE UPDATE OR DELETE ON chat_end_events
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER chat_end_events_no_truncate BEFORE TRUNCATE ON chat_end_events
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();
GRANT SELECT, INSERT ON chat_end_events TO clinic_app;
RESET ROLE;
