-- Reverse 0008 (dev only). Refuses if any withdrawal, single-owner override or deactivation
-- was recorded (those records are append-only and must not disappear).
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM template_approval_withdrawals)
     OR EXISTS (SELECT 1 FROM template_single_owner_overrides)
     OR EXISTS (SELECT 1 FROM user_deactivations)
     OR EXISTS (SELECT 1 FROM template_versions
                 WHERE state = 'withdrawn' OR approval_basis = 'guard_override_single_owner') THEN
    RAISE EXCEPTION '0008 down: withdrawals, single-owner overrides or deactivations are recorded';
  END IF;
END
$$;

DROP FUNCTION withdraw_template_approval(uuid, text, text);
DROP TABLE template_override_supersessions;
DROP TABLE template_approval_withdrawals;
DROP FUNCTION approve_template_single_owner(uuid, text, text);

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

DROP TRIGGER template_versions_single_owner ON template_versions;
DROP FUNCTION template_versions_single_owner_check();
DROP FUNCTION template_single_owner_override_valid(uuid);
DROP TABLE template_single_owner_overrides;

CREATE OR REPLACE FUNCTION template_override_valid(p_template_version_id uuid) RETURNS boolean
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

DROP FUNCTION deactivate_user(text, text, text);
DROP TRIGGER users_deactivation_guard ON users;
DROP FUNCTION users_deactivation_guard();
DROP TABLE user_deactivations;

DELETE FROM artifact_transitions
 WHERE artifact = 'template_version' AND from_state = 'approved' AND to_state = 'withdrawn';

ALTER TABLE template_versions
  DROP CONSTRAINT template_versions_guard_before_approval,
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
                    false)),
  DROP CONSTRAINT template_versions_approval_basis_check,
  ADD CONSTRAINT template_versions_approval_basis_check
    CHECK (approval_basis IN ('seed_profile_unguarded', 'guard_override_two_person')),
  DROP CONSTRAINT template_versions_state_check,
  ADD CONSTRAINT template_versions_state_check
    CHECK (state IN ('draft', 'approved', 'rejected', 'superseded'));

RESET ROLE;
