-- Voice calls (Phase 7 part 2, ADR 0026).
--   A browser "phone" call is a conversation like a chat (same transcript, offers, escalations,
--   front-desk console, takeover), with channel 'voice' and a `voice:` ref.
--   voice_call_events: append-only record of what happened on the call that is not a message:
--   AI disclosure played, consent given / declined (and how: key or speech), language chosen,
--   staff requested (key 0 or "staff"), barge-in, emergency interrupt on a partial transcript,
--   end. Codes and numbers only, never transcript text (H11-C6).
SET ROLE clinic_owner;
SET search_path = clinic, public;

ALTER TABLE chat_conversations
  ADD COLUMN channel text NOT NULL DEFAULT 'chat' CHECK (channel IN ('chat', 'voice'));
ALTER TABLE chat_conversations DROP CONSTRAINT chat_conversations_ref_check;
ALTER TABLE chat_conversations ADD CONSTRAINT chat_conversations_ref_check
  CHECK (ref ~ ('^' || channel || ':[0-9a-f]{32}$'));

CREATE TABLE voice_call_events (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id  uuid NOT NULL REFERENCES chat_conversations (id),
  kind             text NOT NULL CHECK (kind IN (
                     'call_started', 'disclosure_played', 'consent_given', 'consent_declined',
                     'consent_timeout', 'language_chosen', 'staff_requested', 'barge_in',
                     'emergency_interrupt', 'asr_suspect', 'tts_fallback', 'call_ended')),
  detail           jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX voice_call_events_conv ON voice_call_events (conversation_id, id);

-- Consent is recorded only on a voice conversation; a consent row carries how it was given.
CREATE FUNCTION voice_call_event_check() RETURNS trigger
  LANGUAGE plpgsql AS $$
BEGIN
  IF (SELECT channel FROM chat_conversations WHERE id = NEW.conversation_id) <> 'voice' THEN
    RAISE EXCEPTION 'voice_call_events: not a voice conversation';
  END IF;
  IF NEW.kind IN ('consent_given', 'consent_declined')
     AND NOT (NEW.detail ? 'method' AND NEW.detail ->> 'method' IN ('key', 'speech')) THEN
    RAISE EXCEPTION 'voice_call_events: consent needs a method (key or speech)';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER voice_call_events_check BEFORE INSERT ON voice_call_events
  FOR EACH ROW EXECUTE FUNCTION voice_call_event_check();
CREATE TRIGGER voice_call_events_append_only BEFORE UPDATE OR DELETE ON voice_call_events
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER voice_call_events_no_truncate BEFORE TRUNCATE ON voice_call_events
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

GRANT SELECT, INSERT ON voice_call_events TO clinic_app;

RESET ROLE;
