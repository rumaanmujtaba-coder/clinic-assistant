-- Reverse 0007 (dev only). Refuses if any override was recorded or used.
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM template_guard_overrides)
     OR EXISTS (SELECT 1 FROM template_versions
                 WHERE approval_basis = 'guard_override_two_person'
                    OR deterministic_result IS NOT NULL) THEN
    RAISE EXCEPTION '0007 down: template guard overrides or deterministic results are recorded';
  END IF;
END
$$;

DROP FUNCTION approve_template_with_override(uuid, text);
DROP FUNCTION record_template_guard_override(uuid, text, text);
DROP FUNCTION record_template_deterministic_check(uuid, text, text);

CREATE OR REPLACE FUNCTION template_version_effective(p_id uuid) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT EXISTS (
    SELECT 1 FROM template_versions tv
     WHERE tv.id = p_id AND tv.state = 'approved'
       AND (tv.approval_basis IS NULL
            OR (tv.approval_basis = 'seed_profile_unguarded'
                AND to_regprocedure('clinic.seed_approve_template(uuid, uuid)') IS NOT NULL)))
$$;

DROP TRIGGER template_versions_override ON template_versions;
DROP FUNCTION template_versions_override_check();
DROP FUNCTION template_override_valid(uuid);
DROP FUNCTION template_approver_roles();
DROP TABLE template_guard_overrides;

DROP TRIGGER template_versions_guard ON template_versions;
CREATE TRIGGER template_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('template_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'guard_model_id',
    'guard_verdict', 'guard_checked_at', 'guard_content_sha256', 'approval_basis',
    'second_verdict', 'second_verdict_note');

ALTER TABLE template_versions
  DROP CONSTRAINT template_versions_guard_before_approval,
  ADD CONSTRAINT template_versions_guard_before_approval
    CHECK (coalesce(state IN ('draft', 'rejected')
                    OR approval_basis IS NOT DISTINCT FROM 'seed_profile_unguarded'
                    OR (guard_verdict IS NOT DISTINCT FROM 'safe'
                        AND guard_model_id IS NOT NULL AND guard_checked_at IS NOT NULL
                        AND guard_content_sha256 IS NOT NULL
                        AND guard_content_sha256 IS NOT DISTINCT FROM content_sha256), false)),
  DROP CONSTRAINT template_versions_approval_basis_check,
  ADD CONSTRAINT template_versions_approval_basis_check
    CHECK (approval_basis IN ('seed_profile_unguarded')),
  DROP COLUMN deterministic_content_sha256,
  DROP COLUMN deterministic_checked_at,
  DROP COLUMN deterministic_checker,
  DROP COLUMN deterministic_result;

RESET ROLE;
