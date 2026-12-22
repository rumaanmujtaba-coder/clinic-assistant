-- Reverse 0019 (dev only). Refuses if any assignment names a clinician.
SET ROLE clinic_owner;
SET search_path = clinic, public;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM alert_actions WHERE assignee_id IS NOT NULL) THEN
    RAISE EXCEPTION '0019 down: escalation assignments are recorded';
  END IF;
END
$$;
DROP TRIGGER alert_actions_assignee_check ON alert_actions;
DROP FUNCTION alert_action_assignee_check();
ALTER TABLE alert_actions DROP COLUMN assignee_id;
RESET ROLE;
