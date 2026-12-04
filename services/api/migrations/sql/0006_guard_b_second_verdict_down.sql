-- Reverse 0006 (dev only). Refuses if any approval relied on guard B.
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM template_versions
              WHERE guard_model_id LIKE 'Qwen/Qwen3-30B-A3B-Instruct-2507-FP8@%') THEN
    RAISE EXCEPTION '0006 down: template versions carry guard B verdicts';
  END IF;
END
$$;

DROP FUNCTION record_template_second_verdict(uuid, text, text);
DROP TRIGGER template_versions_guard ON template_versions;
CREATE TRIGGER template_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('template_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'guard_model_id',
    'guard_verdict', 'guard_checked_at', 'guard_content_sha256', 'approval_basis');
ALTER TABLE template_versions
  DROP CONSTRAINT template_versions_second_verdict_noted,
  DROP CONSTRAINT template_versions_second_verdict_safe,
  DROP COLUMN second_verdict_note,
  DROP COLUMN second_verdict;

RESET ROLE;
