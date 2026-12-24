-- Reverse 0026 (dev only): drop the lockout function and indexes; refuse if a keypad day /
-- specialty offer is recorded (the offer kinds go back to the 0025 list).
SET ROLE clinic_owner;
SET search_path = clinic, public;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM chat_offers WHERE kind IN ('spec_menu', 'day_choice')) THEN
    RAISE EXCEPTION 'chat_offers holds spec_menu / day_choice offers: not reversed';
  END IF;
END $$;
ALTER TABLE chat_offers DROP CONSTRAINT chat_offers_kind_check;
ALTER TABLE chat_offers ADD CONSTRAINT chat_offers_kind_check
  CHECK (kind IN ('slots', 'intake', 'verify', 'appointment', 'drug_readback', 'confirm',
                  'cancel_confirm', 'intake_offer', 'appt_list', 'change_confirm'));
DROP FUNCTION IF EXISTS login_failures_recent(text, text, integer);
DROP INDEX IF EXISTS audit_log_password_reset_idx;
DROP INDEX IF EXISTS audit_log_login_ok_idx;
DROP INDEX IF EXISTS audit_log_login_failed_idx;
RESET ROLE;
