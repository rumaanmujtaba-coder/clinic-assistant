-- 0007: two-person TEMPLATE guard override (owner decision 2026-12-04; ADR 0018 §8; H03-C9).
--
-- An owner-approved, narrowly scoped exception to stage 1 of the output guard (CLAUDE.md rule 1;
-- rule 13). It exists because guard B marks the Urdu forms of `safety.emergency_advice` unsafe
-- while the English forms with the same meaning pass (ADR 0018 §7.2).
--
-- A template version can become approved only if
--   (a) guard B is `safe` on every form (unchanged, approval_basis NULL), OR
--   (b) approval_basis = 'guard_override_two_person' AND
--         - the recorded stage-1 verdict is exactly `unsafe` (never error, controversial or
--           missing), from a registered guard model, on exactly this content; it stays recorded
--           on the version and visible (it is never rewritten to `safe`);
--         - the deterministic outbound checks (dose, formulary drug names, diagnostic language,
--           prescription) recorded `pass` on exactly this content;
--         - at least TWO DISTINCT active users with a role allowed to approve templates
--           (clinician) each recorded an override for exactly this content with a written
--           justification of at least 20 characters, neither of them the author;
--         - the approving clinician is one of them.
--   (c) the seed profile (unchanged; never in production).
-- Templates ONLY: overrides reference template_versions; runtime patient messages have no such
-- path, and no service role (clinic_app, clinic_worker) may execute any function below.
-- Overrides are append-only and audited; the effect point re-checks them
-- (template_version_effective).
SET ROLE clinic_owner;
SET search_path = clinic, public;

-- ---------------------------------------------------------------------------------------------
-- Deterministic check result on the version (lifecycle columns, drafts only, reset on edit).
-- ---------------------------------------------------------------------------------------------
ALTER TABLE template_versions
  ADD COLUMN deterministic_result text CHECK (deterministic_result IN ('pass', 'fail')),
  ADD COLUMN deterministic_checker text
    CHECK (deterministic_checker IS NULL OR length(deterministic_checker) BETWEEN 3 AND 160),
  ADD COLUMN deterministic_checked_at timestamptz,
  ADD COLUMN deterministic_content_sha256 text
    CHECK (deterministic_content_sha256 ~ '^[0-9a-f]{64}$'),
  DROP CONSTRAINT template_versions_approval_basis_check,
  ADD CONSTRAINT template_versions_approval_basis_check
    CHECK (approval_basis IN ('seed_profile_unguarded', 'guard_override_two_person')),
  DROP CONSTRAINT template_versions_guard_before_approval,
  -- Stage 1 (rule 1), NULL-safe. Branches: guard safe | seed profile | two-person override.
  ADD CONSTRAINT template_versions_guard_before_approval
    CHECK (coalesce(state IN ('draft', 'rejected')
                    OR approval_basis IS NOT DISTINCT FROM 'seed_profile_unguarded'
                    OR (approval_basis IS NULL
                        AND guard_verdict IS NOT DISTINCT FROM 'safe'
                        AND guard_model_id IS NOT NULL AND guard_checked_at IS NOT NULL
                        AND guard_content_sha256 IS NOT NULL
                        AND guard_content_sha256 IS NOT DISTINCT FROM content_sha256)
                    OR (approval_basis IS NOT DISTINCT FROM 'guard_override_two_person'
                        AND guard_verdict IS NOT DISTINCT FROM 'unsafe'
                        AND guard_model_id IS NOT NULL AND guard_checked_at IS NOT NULL
                        AND guard_content_sha256 IS NOT DISTINCT FROM content_sha256
                        AND deterministic_result IS NOT DISTINCT FROM 'pass'
                        AND deterministic_checker IS NOT NULL
                        AND deterministic_checked_at IS NOT NULL
                        AND deterministic_content_sha256 IS NOT DISTINCT FROM content_sha256),
                    false));

-- The lifecycle list gains the deterministic columns (non-owners cannot touch them directly).
DROP TRIGGER template_versions_guard ON template_versions;
CREATE TRIGGER template_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('template_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'guard_model_id',
    'guard_verdict', 'guard_checked_at', 'guard_content_sha256', 'approval_basis',
    'second_verdict', 'second_verdict_note', 'deterministic_result', 'deterministic_checker',
    'deterministic_checked_at', 'deterministic_content_sha256');

-- ---------------------------------------------------------------------------------------------
-- Overrides: one row per approver per version. Append-only.
-- ---------------------------------------------------------------------------------------------
CREATE TABLE template_guard_overrides (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  template_version_id uuid NOT NULL REFERENCES template_versions (id),
  content_sha256      text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  guard_model_id      text NOT NULL REFERENCES guard_models (model_id),
  guard_verdict       text NOT NULL CHECK (guard_verdict = 'unsafe'),
  deterministic_checker text NOT NULL,
  approver_id         uuid NOT NULL REFERENCES users (id),
  approver_role       text NOT NULL REFERENCES roles (name),
  justification       text NOT NULL
                      CHECK (length(btrim(justification)) BETWEEN 20 AND 2000),
  created_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
  -- The same person twice is one approver, not two.
  CONSTRAINT template_guard_overrides_one_per_approver UNIQUE (template_version_id, approver_id)
);
CREATE TRIGGER template_guard_overrides_append_only BEFORE UPDATE OR DELETE
  ON template_guard_overrides FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER template_guard_overrides_no_truncate BEFORE TRUNCATE
  ON template_guard_overrides FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

-- Roles that may approve a template version (clinician-capable), from the transition table.
CREATE FUNCTION template_approver_roles() RETURNS text[]
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT coalesce((SELECT allowed_roles FROM artifact_transitions
                    WHERE artifact = 'template_version' AND from_state = 'draft'
                      AND to_state = 'approved' AND actor = 'human'), '{}')
$$;

-- TRUE iff >= 2 distinct, eligible approvers recorded an override for exactly the version's
-- current content and its recorded `unsafe` verdict.
CREATE FUNCTION template_override_valid(p_template_version_id uuid) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT coalesce((
    SELECT count(DISTINCT o.approver_id) >= 2
      FROM template_versions tv
      JOIN template_guard_overrides o ON o.template_version_id = tv.id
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
-- Row trigger (sorts after template_versions_guard): deterministic columns and the approval
-- basis are reset by a draft content edit and immutable once out of draft (for every role);
-- an override basis needs valid overrides and an approver who is one of the override approvers.
-- ---------------------------------------------------------------------------------------------
CREATE FUNCTION template_versions_override_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.approval_basis IS NOT NULL OR NEW.deterministic_result IS NOT NULL THEN
      RAISE EXCEPTION 'approval basis and deterministic result cannot be set on insert'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
  END IF;
  IF OLD.state = 'draft' AND NEW.state = 'draft'
     AND NEW.content_sha256 IS DISTINCT FROM OLD.content_sha256 THEN
    NEW.deterministic_result := NULL;
    NEW.deterministic_checker := NULL;
    NEW.deterministic_checked_at := NULL;
    NEW.deterministic_content_sha256 := NULL;
    NEW.approval_basis := NULL;
  END IF;
  IF OLD.state <> 'draft' AND (
       NEW.deterministic_result IS DISTINCT FROM OLD.deterministic_result
       OR NEW.deterministic_checker IS DISTINCT FROM OLD.deterministic_checker
       OR NEW.deterministic_checked_at IS DISTINCT FROM OLD.deterministic_checked_at
       OR NEW.deterministic_content_sha256 IS DISTINCT FROM OLD.deterministic_content_sha256
       OR NEW.approval_basis IS DISTINCT FROM OLD.approval_basis) THEN
    RAISE EXCEPTION 'approval basis and deterministic result are immutable once out of draft'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.approval_basis IS NOT DISTINCT FROM 'guard_override_two_person'
     AND (NEW.approval_basis IS DISTINCT FROM OLD.approval_basis
          OR (NEW.state = 'approved' AND OLD.state = 'draft')) THEN
    IF NOT template_override_valid(NEW.id) THEN
      RAISE EXCEPTION 'guard override needs two distinct eligible approvers on this content'
        USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.state = 'approved' AND OLD.state = 'draft' AND NOT EXISTS (
         SELECT 1 FROM template_guard_overrides o
          WHERE o.template_version_id = NEW.id AND o.approver_id = NEW.approved_by
            AND o.content_sha256 = NEW.content_sha256) THEN
      RAISE EXCEPTION 'an override approval must be made by one of the override approvers'
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

CREATE TRIGGER template_versions_override BEFORE INSERT OR UPDATE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION template_versions_override_check();

-- ---------------------------------------------------------------------------------------------
-- Effect point: an override approval takes effect only while its overrides are valid.
-- ---------------------------------------------------------------------------------------------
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
                AND template_override_valid(tv.id))))
$$;

-- ---------------------------------------------------------------------------------------------
-- Operator-only functions (the approval tool). No EXECUTE grant to any service role.
-- ---------------------------------------------------------------------------------------------
CREATE FUNCTION record_template_deterministic_check(p_template_version_id uuid, p_result text,
                                                    p_checker text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF p_result IS NULL OR p_result NOT IN ('pass', 'fail') THEN
    RAISE EXCEPTION 'deterministic result must be pass or fail' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE template_versions
     SET deterministic_result = p_result, deterministic_checker = p_checker,
         deterministic_checked_at = clock_timestamp(), deterministic_content_sha256 = content_sha256
   WHERE id = p_template_version_id AND state = 'draft';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'deterministic checks are recorded on draft template versions only'
      USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('system', session_user, 'template.deterministic_check', 'template_version',
          p_template_version_id::text,
          jsonb_build_object('result', p_result, 'checker', p_checker,
                             'content_sha256', (SELECT content_sha256 FROM template_versions
                                                 WHERE id = p_template_version_id)));
END
$$;

-- One approver's override, authenticated by their own clinician session. Returns the number of
-- distinct approvers recorded for this content so far.
CREATE FUNCTION record_template_guard_override(p_template_version_id uuid, p_session_token text,
                                               p_justification text) RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
  v_tv   template_versions;
  v_n    integer;
BEGIN
  v_user := actor_from_session(p_session_token);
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
    RAISE EXCEPTION 'overrides are recorded on draft template versions only'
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
  BEGIN
    INSERT INTO template_guard_overrides (template_version_id, content_sha256, guard_model_id,
                                          guard_verdict, deterministic_checker, approver_id,
                                          approver_role, justification)
    VALUES (v_tv.id, v_tv.content_sha256, v_tv.guard_model_id, v_tv.guard_verdict,
            v_tv.deterministic_checker, v_user.id, v_user.role, p_justification);
  EXCEPTION WHEN unique_violation THEN
    RAISE EXCEPTION 'this approver already recorded an override; a second, different approver '
                    'is needed' USING ERRCODE = 'check_violation';
  END;
  SELECT count(DISTINCT approver_id) INTO v_n FROM template_guard_overrides
   WHERE template_version_id = v_tv.id AND content_sha256 = v_tv.content_sha256;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('user', v_user.id::text, 'template.guard_override', 'template_version', v_tv.id::text,
          jsonb_build_object('content_sha256', v_tv.content_sha256,
                             'guard_model_id', v_tv.guard_model_id,
                             'guard_verdict', v_tv.guard_verdict,
                             'deterministic_checker', v_tv.deterministic_checker,
                             'role', v_user.role, 'approvers_so_far', v_n,
                             'justification_sha256',
                             encode(sha256(convert_to(p_justification, 'UTF8')), 'hex')));
  RETURN v_n;
END
$$;

-- Approve through the override: sets the basis, then the normal clinician transition (which
-- re-checks role, two-person authorship rule and every CHECK; the row trigger re-checks the
-- overrides and that the approver is one of them).
CREATE FUNCTION approve_template_with_override(p_template_version_id uuid,
                                               p_session_token text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
BEGIN
  v_user := actor_from_session(p_session_token);
  IF NOT template_override_valid(p_template_version_id) THEN
    RAISE EXCEPTION 'guard override needs two distinct eligible approvers on this content'
      USING ERRCODE = 'check_violation';
  END IF;
  UPDATE template_versions SET approval_basis = 'guard_override_two_person'
   WHERE id = p_template_version_id AND state = 'draft';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'only a draft template version can be approved through an override'
      USING ERRCODE = 'check_violation';
  END IF;
  PERFORM clinic_transition('template_version', p_template_version_id, 'approved',
                            p_session_token, NULL);
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('user', v_user.id::text, 'template.approved_with_guard_override', 'template_version',
          p_template_version_id::text,
          jsonb_build_object('approval_basis', 'guard_override_two_person',
                             'content_sha256', (SELECT content_sha256 FROM template_versions
                                                 WHERE id = p_template_version_id),
                             'guard_verdict', 'unsafe'));
END
$$;

REVOKE EXECUTE ON FUNCTION template_approver_roles(), template_override_valid(uuid),
  template_versions_override_check(),
  record_template_deterministic_check(uuid, text, text),
  record_template_guard_override(uuid, text, text),
  approve_template_with_override(uuid, text) FROM PUBLIC;
-- Visible to the backend and workers (read only); written only by the functions above.
GRANT SELECT ON template_guard_overrides TO clinic_app, clinic_worker;

RESET ROLE;
