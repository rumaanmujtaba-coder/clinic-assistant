-- Reverse 0020 (dev only). Refuses if any removal is recorded.
SET ROLE clinic_owner;
SET search_path = clinic, public;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM waitlist_removals) THEN
    RAISE EXCEPTION '0020 down: waitlist removals are recorded';
  END IF;
END
$$;
DROP TABLE waitlist_removals;
RESET ROLE;
