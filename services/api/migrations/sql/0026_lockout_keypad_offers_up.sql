-- L-2 (ADR 0039 §5): staff login lockout. Failed logins are already appended to the audit log
-- (`auth.login_failed`, with the sha256 of the username, never the username); the lockout counts
-- recent ones. These partial indexes keep that count cheap. Nothing is updated or deleted:
-- the audit log stays append-only (rule 4), and a lockout simply expires with time.
SET ROLE clinic_owner;
SET search_path = clinic, public;
CREATE INDEX audit_log_login_failed_idx ON audit_log ((details ->> 'username_sha256'), occurred_at)
  WHERE action = 'auth.login_failed';
-- A successful login (actor_id = the user) or a password reset (entity_id = the user) starts
-- the count again.
CREATE INDEX audit_log_login_ok_idx ON audit_log (actor_id, occurred_at)
  WHERE action = 'auth.login';
CREATE INDEX audit_log_password_reset_idx ON audit_log (entity_id, occurred_at)
  WHERE action = 'user.password_reset';

-- The backend role may only INSERT into the audit log (H15-C1). It gets this one number through
-- a SECURITY DEFINER function: failed sign-ins for this username hash since the later of
-- (now - window), the user's last successful sign-in and their last password reset. It returns
-- a count only, never a row.
CREATE FUNCTION login_failures_recent(p_username_sha256 text, p_user_id text, p_window_s integer)
  RETURNS integer
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT count(*)::integer FROM audit_log
   WHERE action = 'auth.login_failed'
     AND details ->> 'username_sha256' = p_username_sha256
     AND occurred_at > greatest(
           now() - make_interval(secs => least(greatest(p_window_s, 1), 86400)),
           coalesce((SELECT max(occurred_at) FROM audit_log
                      WHERE action = 'auth.login' AND actor_id = p_user_id), '-infinity'),
           coalesce((SELECT max(occurred_at) FROM audit_log
                      WHERE action = 'user.password_reset' AND entity_id = p_user_id), '-infinity'))
$$;
REVOKE ALL ON FUNCTION login_failures_recent(text, text, integer) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION login_failures_recent(text, text, integer) TO clinic_app;

-- K-2 (ADR 0039 §8): keypad booking offers the kind of doctor, then days with free times, as
-- numbered choices (3 at a time, 9 for more).
ALTER TABLE chat_offers DROP CONSTRAINT chat_offers_kind_check;
ALTER TABLE chat_offers ADD CONSTRAINT chat_offers_kind_check
  CHECK (kind IN ('slots', 'intake', 'verify', 'appointment', 'drug_readback', 'confirm',
                  'cancel_confirm', 'intake_offer', 'appt_list', 'change_confirm',
                  'spec_menu', 'day_choice'));
RESET ROLE;
