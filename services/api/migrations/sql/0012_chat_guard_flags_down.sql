-- Reverse 0012 (dev only). Refuses if any guard flag was recorded.
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM chat_guard_flags) THEN
    RAISE EXCEPTION '0012 down: chat guard flags are recorded';
  END IF;
END
$$;

DROP TABLE chat_guard_flags;

RESET ROLE;
