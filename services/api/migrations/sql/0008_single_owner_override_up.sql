-- 0008: single-owner TEMPLATE guard override, audited withdrawal, account deactivation
-- (owner correction and decision 2026-12-07; ADR 0018 §8.6-§8.8; H03-C9).
--
-- Correction: the two-person override of safety.emergency_advice v2 was NOT independent (one
-- operator ran both approvals; the second account was created by the same person). Records stay
-- append-only, so this migration adds:
--   1. an audited WITHDRAW path for an approved template version (state approved -> withdrawn;
--      append-only withdrawal row with a written reason; every override row of that version is
--      marked superseded in an append-only table; the original override rows are never changed);
--   2. audited ACCOUNT DEACTIVATION (append-only record with a reason; open sessions revoked).
--      Inactive users cannot log in (auth.py) or act (actor_from_session); an override approver
--      who is no longer active no longer counts, so such an override stops taking effect;
--   3. a SINGLE-OWNER override (owner decision: solo project, no second reviewer available,
--      guard A not used): ONE approver with a template-approving role, a written justification
--      (>= 20 characters), guard B exactly `unsafe` on this content (kept, never rewritten), and
--      the deterministic checks `pass` on this content. Templates only. Every record carries the
--      fixed statement 'single owner approval — no independent second check'. It replaces the
--      two-person rule in the tooling; the 0007 two-person functions stay for the historical
--      records (and remain stricter), no service role may execute any of these functions.
SET ROLE clinic_owner;
SET search_path = clinic, public;

-- ---------------------------------------------------------------------------------------------
-- Template versions: `withdrawn` state, single-owner basis, stage-1 CHECK with the new branch.
-- ---------------------------------------------------------------------------------------------
ALTER TABLE template_versions
  DROP CONSTRAINT template_versions_state_check,
  ADD CONSTRAINT template_versions_state_check
    CHECK (state IN ('draft', 'approved', 'rejected', 'superseded', 'withdrawn')),
  DROP CONSTRAINT template_versions_approval_basis_check,
  ADD CONSTRAINT template_versions_approval_basis_check
    CHECK (approval_basis IN ('seed_profile_unguarded', 'guard_override_two_person',
                              'guard_override_single_owner')),
  DROP CONSTRAINT template_versions_guard_before_approval,
  ADD CONSTRAINT template_versions_guard_before_approval
    CHECK (coalesce(state IN ('draft', 'rejected')
                    OR approval_basis IS NOT DISTINCT FROM 'seed_profile_unguarded'
                    OR (approval_basis IS NULL
                        AND guard_verdict IS NOT DISTINCT FROM 'safe'
                        AND guard_model_id IS NOT NULL AND guard_checked_at IS NOT NULL
                        AND guard_content_sha256 IS NOT NULL
                        AND guard_content_sha256 IS NOT DISTINCT FROM content_sha256)
                    OR (approval_basis IN ('guard_override_two_person',
                                           'guard_override_single_owner')
                        AND guard_verdict IS NOT DISTINCT FROM 'unsafe'
                        AND guard_model_id IS NOT NULL AND guard_checked_at IS NOT NULL
                        AND guard_content_sha256 IS NOT DISTINCT FROM content_sha256
                        AND deterministic_result IS NOT DISTINCT FROM 'pass'
                        AND deterministic_checker IS NOT NULL
                        AND deterministic_checked_at IS NOT NULL
                        AND deterministic_content_sha256 IS NOT DISTINCT FROM content_sha256),
                    false));

-- approved -> withdrawn exists only as a SYSTEM transition: clinic_transition (human actors)
-- refuses it, so the only way is withdraw_template_approval() below (reason recorded).
INSERT INTO artifact_transitions (artifact, from_state, to_state, actor, allowed_roles)
VALUES ('template_version', 'approved', 'withdrawn', 'system', '{}');

-- ---------------------------------------------------------------------------------------------
-- Account deactivation (append-only record).
-- ---------------------------------------------------------------------------------------------
CREATE TABLE user_deactivations (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id     uuid NOT NULL UNIQUE REFERENCES users (id),
  reason      text NOT NULL CHECK (length(btrim(reason)) BETWEEN 20 AND 2000),
  actor       text NOT NULL CHECK (length(btrim(actor)) BETWEEN 3 AND 200),
  created_at  timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER user_deactivations_append_only BEFORE UPDATE OR DELETE
  ON user_deactivations FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER user_deactivations_no_truncate BEFORE TRUNCATE
  ON user_deactivations FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

-- A deactivated account stays deactivated: is_active cannot go back to true while a
-- deactivation record exists (a re-activation would need its own reviewed path).
CREATE FUNCTION users_deactivation_guard() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF NEW.is_active AND EXISTS (SELECT 1 FROM user_deactivations d WHERE d.user_id = NEW.id) THEN
    RAISE EXCEPTION 'a deactivated account cannot be re-activated'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER users_deactivation_guard BEFORE UPDATE ON users
  FOR EACH ROW EXECUTE FUNCTION users_deactivation_guard();

CREATE FUNCTION deactivate_user(p_username text, p_reason text, p_actor text) RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
  v_n    integer;
BEGIN
  IF p_reason IS NULL OR length(btrim(p_reason)) < 20 THEN
    RAISE EXCEPTION 'a deactivation needs a written reason of at least 20 characters'
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO v_user FROM users WHERE username = p_username FOR UPDATE;
  IF v_user.id IS NULL THEN
    RAISE EXCEPTION 'unknown user' USING ERRCODE = 'no_data_found';
  END IF;
  IF NOT v_user.is_active THEN
    RAISE EXCEPTION 'user is already inactive' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO user_deactivations (user_id, reason, actor) VALUES (v_user.id, p_reason, p_actor);
  UPDATE users SET is_active = false WHERE id = v_user.id;
  UPDATE auth_sessions SET revoked_at = clock_timestamp()
   WHERE user_id = v_user.id AND revoked_at IS NULL;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('system', p_actor, 'user.deactivated', 'user', v_user.id::text,
          jsonb_build_object('role', v_user.role, 'reason', p_reason, 'sessions_revoked', v_n));
  RETURN v_user.id;
END
$$;

-- ---------------------------------------------------------------------------------------------
-- Two-person override (0007): an approver who is no longer active no longer counts, so an
-- override that depended on a deactivated account stops taking effect at once (fail closed).
-- ---------------------------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION template_override_valid(p_template_version_id uuid) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT coalesce((
    SELECT count(DISTINCT o.approver_id) >= 2
      FROM template_versions tv
      JOIN template_guard_overrides o ON o.template_version_id = tv.id
      JOIN users u ON u.id = o.approver_id AND u.is_active
     WHERE tv.id = p_template_version_id
       AND tv.guard_verdict = 'unsafe'
       AND tv.guard_content_sha256 = tv.content_sha256
       AND tv.deterministic_result = 'pass'
       AND tv.deterministic_content_sha256 = tv.content_sha256
       AND o.content_sha256 = tv.content_sha256
       AND o.guard_model_id = tv.guard_model_id
       AND o.approver_id IS DISTINCT FROM tv.created_by
       AND o.approver_role = ANY (template_approver_roles())
       AND length(btrim(o.justification)) >= 20), false)
$$;

-- ---------------------------------------------------------------------------------------------
-- Single-owner override (append-only; one per version).
-- ---------------------------------------------------------------------------------------------
CREATE TABLE template_single_owner_overrides (
  id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  template_version_id   uuid NOT NULL UNIQUE REFERENCES template_versions (id),
  content_sha256        text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  guard_model_id        text NOT NULL REFERENCES guard_models (model_id),
  guard_verdict         text NOT NULL CHECK (guard_verdict = 'unsafe'),
  deterministic_checker text NOT NULL,
  approver_id           uuid NOT NULL REFERENCES users (id),
  approver_role         text NOT NULL REFERENCES roles (name),
  justification         text NOT NULL
                        CHECK (length(btrim(justification)) BETWEEN 20 AND 2000),
  -- Fixed, so no record can ever read as an independently checked approval.
  independence          text NOT NULL
                        CHECK (independence = 'single owner approval — no independent second check'),
  created_at            timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER template_single_owner_overrides_append_only BEFORE UPDATE OR DELETE
  ON template_single_owner_overrides FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER template_single_owner_overrides_no_truncate BEFORE TRUNCATE
  ON template_single_owner_overrides FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

CREATE FUNCTION template_single_owner_override_valid(p_template_version_id uuid) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT EXISTS (
    SELECT 1
      FROM template_versions tv
      JOIN template_single_owner_overrides o ON o.template_version_id = tv.id
      JOIN users u ON u.id = o.approver_id AND u.is_active
     WHERE tv.id = p_template_version_id
       AND tv.guard_verdict = 'unsafe'
       AND tv.guard_content_sha256 = tv.content_sha256
       AND tv.deterministic_result = 'pass'
       AND tv.deterministic_content_sha256 = tv.content_sha256
       AND o.content_sha256 = tv.content_sha256
       AND o.guard_model_id = tv.guard_model_id
       AND o.approver_id IS DISTINCT FROM tv.created_by
       AND o.approver_role = ANY (template_approver_roles())
       AND (tv.approved_by IS NULL OR tv.approved_by = o.approver_id)
       AND length(btrim(o.justification)) >= 20)
$$;

-- Row trigger: a single-owner basis needs a valid single-owner override by the approver.
CREATE FUNCTION template_versions_single_owner_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF NEW.approval_basis IS NOT DISTINCT FROM 'guard_override_single_owner'
     AND (TG_OP = 'INSERT' OR NEW.approval_basis IS DISTINCT FROM OLD.approval_basis
          OR (NEW.state = 'approved' AND OLD.state = 'draft')) THEN
    IF NOT EXISTS (
         SELECT 1 FROM template_single_owner_overrides o
          WHERE o.template_version_id = NEW.id AND o.content_sha256 = NEW.content_sha256
            AND (NEW.approved_by IS NULL OR o.approver_id = NEW.approved_by)) THEN
      RAISE EXCEPTION 'single-owner override needs its override record by the approver'
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER template_versions_single_owner BEFORE INSERT OR UPDATE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION template_versions_single_owner_check();

-- Effect point: + single-owner branch; a withdrawn version is never effective (state check).
CREATE OR REPLACE FUNCTION template_version_effective(p_id uuid) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT EXISTS (
    SELECT 1 FROM template_versions tv
     WHERE tv.id = p_id AND tv.state = 'approved'
       AND (tv.approval_basis IS NULL
            OR (tv.approval_basis = 'seed_profile_unguarded'
                AND to_regprocedure('clinic.seed_approve_template(uuid, uuid)') IS NOT NULL)
            OR (tv.approval_basis = 'guard_override_two_person'
                AND template_override_valid(tv.id))
            OR (tv.approval_basis = 'guard_override_single_owner'
                AND template_single_owner_override_valid(tv.id))))
$$;

CREATE FUNCTION approve_template_single_owner(p_template_version_id uuid, p_session_token text,
                                              p_justification text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
  v_tv   template_versions;
  c_stmt constant text := 'single owner approval — no independent second check';
BEGIN
  v_user := actor_from_session(p_session_token);  -- active users only
  IF NOT (v_user.role = ANY (template_approver_roles())) THEN
    RAISE EXCEPTION 'role % may not override a template guard verdict', v_user.role
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_justification IS NULL OR length(btrim(p_justification)) < 20 THEN
    RAISE EXCEPTION 'an override needs a written justification of at least 20 characters'
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO v_tv FROM template_versions WHERE id = p_template_version_id FOR UPDATE;
  IF v_tv.id IS NULL THEN
    RAISE EXCEPTION 'overrides apply to template versions only' USING ERRCODE = 'no_data_found';
  END IF;
  IF v_tv.state <> 'draft' THEN
    RAISE EXCEPTION 'only a draft template version can be approved through an override'
      USING ERRCODE = 'check_violation';
  END IF;
  IF v_tv.guard_verdict IS DISTINCT FROM 'unsafe' OR v_tv.guard_model_id IS NULL
     OR v_tv.guard_content_sha256 IS DISTINCT FROM v_tv.content_sha256 THEN
    RAISE EXCEPTION 'an override needs a recorded guard verdict of exactly unsafe on this content'
      USING ERRCODE = 'check_violation';
  END IF;
  IF v_tv.deterministic_result IS DISTINCT FROM 'pass'
     OR v_tv.deterministic_content_sha256 IS DISTINCT FROM v_tv.content_sha256 THEN
    RAISE EXCEPTION 'an override needs the deterministic checks to pass on this content'
      USING ERRCODE = 'check_violation';
  END IF;
  IF v_tv.created_by IS NOT DISTINCT FROM v_user.id THEN
    RAISE EXCEPTION 'the author of a template version cannot override its guard verdict'
      USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO template_single_owner_overrides (template_version_id, content_sha256,
         guard_model_id, guard_verdict, deterministic_checker, approver_id, approver_role,
         justification, independence)
  VALUES (v_tv.id, v_tv.content_sha256, v_tv.guard_model_id, v_tv.guard_verdict,
          v_tv.deterministic_checker, v_user.id, v_user.role, p_justification, c_stmt);
  UPDATE template_versions SET approval_basis = 'guard_override_single_owner'
   WHERE id = v_tv.id;
  PERFORM clinic_transition('template_version', v_tv.id, 'approved', p_session_token, NULL);
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('user', v_user.id::text, 'template.approved_single_owner_override', 'template_version',
          v_tv.id::text,
          jsonb_build_object('approval_basis', 'guard_override_single_owner',
                             'independence', c_stmt,
                             'content_sha256', v_tv.content_sha256,
                             'guard_model_id', v_tv.guard_model_id, 'guard_verdict', 'unsafe',
                             'deterministic_checker', v_tv.deterministic_checker,
                             'role', v_user.role, 'justification', p_justification));
END
$$;

-- ---------------------------------------------------------------------------------------------
-- Withdrawal of an approved template version (append-only; supersedes its override rows).
-- ---------------------------------------------------------------------------------------------
CREATE TABLE template_approval_withdrawals (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  template_version_id uuid NOT NULL UNIQUE REFERENCES template_versions (id),
  content_sha256      text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  previous_basis      text,
  withdrawn_by        uuid NOT NULL REFERENCES users (id),
  withdrawn_by_role   text NOT NULL REFERENCES roles (name),
  reason              text NOT NULL CHECK (length(btrim(reason)) BETWEEN 20 AND 2000),
  created_at          timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER template_approval_withdrawals_append_only BEFORE UPDATE OR DELETE
  ON template_approval_withdrawals FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER template_approval_withdrawals_no_truncate BEFORE TRUNCATE
  ON template_approval_withdrawals FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

-- Marks (never edits) the override rows of a withdrawn version as superseded.
CREATE TABLE template_override_supersessions (
  override_id    uuid PRIMARY KEY,
  override_kind  text NOT NULL CHECK (override_kind IN ('two_person', 'single_owner')),
  withdrawal_id  uuid NOT NULL REFERENCES template_approval_withdrawals (id),
  created_at     timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TRIGGER template_override_supersessions_append_only BEFORE UPDATE OR DELETE
  ON template_override_supersessions FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER template_override_supersessions_no_truncate BEFORE TRUNCATE
  ON template_override_supersessions FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

CREATE FUNCTION withdraw_template_approval(p_template_version_id uuid, p_session_token text,
                                           p_reason text) RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
  v_tv   template_versions;
  v_wid  uuid;
  v_n    integer;
BEGIN
  v_user := actor_from_session(p_session_token);  -- active users only
  IF NOT (v_user.role = ANY (template_approver_roles())) THEN
    RAISE EXCEPTION 'role % may not withdraw a template approval', v_user.role
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_reason IS NULL OR length(btrim(p_reason)) < 20 THEN
    RAISE EXCEPTION 'a withdrawal needs a written reason of at least 20 characters'
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO v_tv FROM template_versions WHERE id = p_template_version_id FOR UPDATE;
  IF v_tv.id IS NULL THEN
    RAISE EXCEPTION 'unknown template version' USING ERRCODE = 'no_data_found';
  END IF;
  IF v_tv.state <> 'approved' THEN
    RAISE EXCEPTION 'only an approved template version can be withdrawn (state %)', v_tv.state
      USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO template_approval_withdrawals (template_version_id, content_sha256, previous_basis,
                                             withdrawn_by, withdrawn_by_role, reason)
  VALUES (v_tv.id, v_tv.content_sha256, v_tv.approval_basis, v_user.id, v_user.role, p_reason)
  RETURNING id INTO v_wid;
  UPDATE template_versions SET state = 'withdrawn' WHERE id = v_tv.id;
  INSERT INTO template_override_supersessions (override_id, override_kind, withdrawal_id)
  SELECT o.id, 'two_person', v_wid FROM template_guard_overrides o
   WHERE o.template_version_id = v_tv.id
  UNION ALL
  SELECT o.id, 'single_owner', v_wid FROM template_single_owner_overrides o
   WHERE o.template_version_id = v_tv.id;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('user', v_user.id::text, 'template.approval_withdrawn', 'template_version',
          v_tv.id::text,
          jsonb_build_object('previous_basis', v_tv.approval_basis,
                             'content_sha256', v_tv.content_sha256, 'role', v_user.role,
                             'reason', p_reason, 'overrides_superseded', v_n));
  RETURN v_wid;
END
$$;

REVOKE EXECUTE ON FUNCTION users_deactivation_guard(), deactivate_user(text, text, text),
  template_single_owner_override_valid(uuid), template_versions_single_owner_check(),
  approve_template_single_owner(uuid, text, text),
  withdraw_template_approval(uuid, text, text) FROM PUBLIC;
GRANT SELECT ON user_deactivations, template_single_owner_overrides,
  template_approval_withdrawals, template_override_supersessions TO clinic_app, clinic_worker;

RESET ROLE;
