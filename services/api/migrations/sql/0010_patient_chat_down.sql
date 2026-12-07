-- Reverse 0010 (dev only). Refuses if any chat or alert action was recorded (append-only).
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM chat_messages) OR EXISTS (SELECT 1 FROM alert_actions) THEN
    RAISE EXCEPTION '0010 down: chat messages or alert actions are recorded';
  END IF;
END
$$;

DROP TABLE alert_actions;
DROP VIEW chat_conversation_mode;
DROP TABLE chat_messages;
DROP TABLE chat_mode_events;
DROP TABLE chat_conversations;
DROP FUNCTION chat_patient_bind_once();

RESET ROLE;
