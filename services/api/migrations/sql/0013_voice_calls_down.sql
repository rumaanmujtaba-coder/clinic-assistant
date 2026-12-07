-- Reverse 0013 (dev only). Refuses if any voice conversation or call event exists.
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM voice_call_events)
     OR EXISTS (SELECT 1 FROM chat_conversations WHERE channel = 'voice') THEN
    RAISE EXCEPTION '0013 down: voice calls are recorded';
  END IF;
END
$$;

DROP TABLE voice_call_events;
DROP FUNCTION voice_call_event_check();
ALTER TABLE chat_conversations DROP CONSTRAINT chat_conversations_ref_check;
ALTER TABLE chat_conversations ADD CONSTRAINT chat_conversations_ref_check
  CHECK (ref ~ '^chat:[0-9a-f]{32}$');
ALTER TABLE chat_conversations DROP COLUMN channel;

RESET ROLE;
