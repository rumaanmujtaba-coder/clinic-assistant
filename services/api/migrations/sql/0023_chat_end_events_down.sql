-- Reverse 0023 (dev only). Refuses if any chat was ended by a patient (append-only data).
SET ROLE clinic_owner;
SET search_path = clinic, public;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM chat_end_events) THEN
    RAISE EXCEPTION '0023 down: chat end events are recorded';
  END IF;
END
$$;
DROP TABLE chat_end_events;
RESET ROLE;
