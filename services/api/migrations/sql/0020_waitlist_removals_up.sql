-- 0020 front desk removes a patient from the waitlist (owner item, 2026-12-22).
--
-- waitlist_removals: one row per removal of a waitlist entry by a front-desk user, with the
-- REQUIRED staff-only reason (free text written by staff; never sent or shown to the patient,
-- never copied into the audit log: the audit entry carries its sha256, as escalation
-- resolutions do). The entry itself ends as 'cancelled' through the same code path as a patient
-- leaving (a live offer is withdrawn and passes to the next person). Append-only.
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.
SET ROLE clinic_owner;
SET search_path = clinic, public;

CREATE TABLE waitlist_removals (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  waitlist_id  uuid NOT NULL UNIQUE REFERENCES waitlist (id),
  reason       text NOT NULL CHECK (length(btrim(reason)) BETWEEN 3 AND 500),
  actor_id     uuid NOT NULL REFERENCES users (id),
  created_at   timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER waitlist_removals_append_only BEFORE UPDATE OR DELETE ON waitlist_removals
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER waitlist_removals_no_truncate BEFORE TRUNCATE ON waitlist_removals
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();
GRANT SELECT, INSERT ON waitlist_removals TO clinic_app;

RESET ROLE;
