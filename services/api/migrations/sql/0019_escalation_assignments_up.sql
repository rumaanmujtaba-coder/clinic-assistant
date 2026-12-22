-- 0019 escalation assignments (owner items E-y / E-z, 2026-12-22).
--
-- alert_actions.assignee_id: the clinician an 'assign_clinician' action names (front desk picks
-- one, or a clinician presses "assign to me"). NULL keeps the old meaning ("a clinician is
-- needed", nobody named yet). The table stays append-only: a re-assignment is a new row and the
-- latest named assignee is the one shown. A trigger checks that the assignee is an ACTIVE
-- clinician. The escalation itself is never changed here (rule 2: only a clinician resolves it,
-- through resolve_escalation(), as a new row).
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.
SET ROLE clinic_owner;
SET search_path = clinic, public;

ALTER TABLE alert_actions ADD COLUMN assignee_id uuid REFERENCES users (id);
ALTER TABLE alert_actions ADD CONSTRAINT alert_actions_assignee_action
  CHECK (assignee_id IS NULL OR action = 'assign_clinician');
CREATE INDEX alert_actions_assignee_idx ON alert_actions (assignee_id, created_at)
  WHERE assignee_id IS NOT NULL;

CREATE FUNCTION alert_action_assignee_check() RETURNS trigger
  LANGUAGE plpgsql SET search_path = clinic, pg_temp AS $$
BEGIN
  IF NEW.assignee_id IS NOT NULL AND NOT EXISTS (
       SELECT 1 FROM users u WHERE u.id = NEW.assignee_id AND u.role = 'clinician'
          AND u.is_active) THEN
    RAISE EXCEPTION 'an escalation can only be assigned to an active clinician'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER alert_actions_assignee_check BEFORE INSERT ON alert_actions
  FOR EACH ROW EXECUTE FUNCTION alert_action_assignee_check();

RESET ROLE;
