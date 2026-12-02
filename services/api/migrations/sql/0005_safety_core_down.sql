-- Reverse 0005 (dev only). Refuses if templates or 'review' escalations exist.
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM templates) THEN
    RAISE EXCEPTION '0005 down expects clinic.templates to be empty';
  END IF;
END
$$;

ALTER TABLE escalations DROP CONSTRAINT escalations_severity_check;
ALTER TABLE escalations ADD CONSTRAINT escalations_severity_check
  CHECK (severity IN ('urgent', 'emergency'));

-- Effect-point functions back to their 0001 form.
CREATE OR REPLACE FUNCTION queue_patient_message(p_message_id uuid) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  m  patient_messages;
  tv template_versions;
BEGIN
  SELECT * INTO m FROM patient_messages WHERE id = p_message_id FOR UPDATE;
  IF m.id IS NULL THEN
    RAISE EXCEPTION 'message not found' USING ERRCODE = 'no_data_found';
  END IF;
  IF m.kind = 'template' THEN
    SELECT * INTO tv FROM template_versions WHERE id = m.template_version_id;
    IF tv.state IS DISTINCT FROM 'approved' THEN
      RAISE EXCEPTION 'template version is not approved and current'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF m.state <> 'draft' THEN
      RAISE EXCEPTION 'only a draft template render can be queued' USING ERRCODE = 'check_violation';
    END IF;
    UPDATE patient_messages
       SET state = 'queued', approved_by = tv.approved_by, approved_at = tv.approved_at,
           queued_at = clock_timestamp()
     WHERE id = p_message_id;
  ELSE
    IF m.state <> 'approved' THEN
      RAISE EXCEPTION 'a % message must be approved by a clinician before it is queued', m.kind
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    UPDATE patient_messages SET state = 'queued', queued_at = clock_timestamp()
     WHERE id = p_message_id;
  END IF;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('system', session_user, 'patient_message.queued', 'patient_message', p_message_id::text,
          m.patient_id, jsonb_build_object('kind', m.kind, 'channel', m.channel));
END
$$;

CREATE OR REPLACE FUNCTION record_gate_result(p_message_id uuid, p_result text, p_reason_code text)
  RETURNS text
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  m        patient_messages;
  v_result text := p_result;
  v_reason text := p_reason_code;
BEGIN
  SELECT * INTO m FROM patient_messages WHERE id = p_message_id FOR UPDATE;
  IF m.id IS NULL OR m.state <> 'queued' THEN
    RAISE EXCEPTION 'only a queued message can be gated' USING ERRCODE = 'check_violation';
  END IF;
  IF v_result NOT IN ('pass', 'block', 'error') THEN
    v_result := 'error';
    v_reason := 'gate.bad_result';
  END IF;
  IF v_result = 'pass' AND m.kind = 'template' AND NOT EXISTS (
       SELECT 1 FROM template_versions WHERE id = m.template_version_id AND state = 'approved') THEN
    v_result := 'block';
    v_reason := 'template.not_current';
  END IF;
  UPDATE patient_messages
     SET gate_result = v_result, gate_reason_code = v_reason, gate_checked_at = clock_timestamp(),
         state = CASE WHEN v_result = 'pass' THEN 'sent' ELSE 'blocked' END,
         sent_at = CASE WHEN v_result = 'pass' THEN clock_timestamp() END
   WHERE id = p_message_id;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('system', session_user, 'patient_message.gate', 'patient_message', p_message_id::text,
          m.patient_id, jsonb_build_object('result', v_result, 'reason_code', v_reason));
  RETURN v_result;
END
$$;

CREATE OR REPLACE FUNCTION record_template_guard(p_template_version_id uuid, p_guard_model_id text,
                                                 p_verdict text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  UPDATE template_versions
     SET guard_model_id = p_guard_model_id, guard_verdict = p_verdict,
         guard_checked_at = clock_timestamp()
   WHERE id = p_template_version_id AND state = 'draft';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'guard verdicts are recorded on drafts only' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('system', session_user, 'template.guard_verdict', 'template_version',
          p_template_version_id::text,
          jsonb_build_object('verdict', p_verdict, 'guard_model_id', p_guard_model_id));
END
$$;

CREATE OR REPLACE FUNCTION sms_mock_effect_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  m patient_messages;
BEGIN
  SELECT * INTO m FROM patient_messages WHERE id = NEW.patient_message_id;
  IF m.channel <> 'sms' OR m.state NOT IN ('queued', 'sent') OR m.gate_result IS DISTINCT FROM 'pass'
     OR m.approved_by IS NULL OR m.approved_at IS NULL THEN
    RAISE EXCEPTION 'mock SMS needs an approved sms message that passed the output gate'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF m.kind = 'template' AND NOT EXISTS (
       SELECT 1 FROM template_versions tv JOIN templates t ON t.id = tv.template_id
        WHERE tv.id = m.template_version_id AND tv.state = 'approved' AND t.phi_level = 'none') THEN
    RAISE EXCEPTION 'mock SMS template must be approved, current and PHI-free'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$;

DROP FUNCTION template_version_effective(uuid);

DROP TRIGGER template_versions_guard ON template_versions;
CREATE TRIGGER template_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('template_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'guard_model_id',
    'guard_verdict', 'guard_checked_at');
DROP TRIGGER template_versions_content_hash ON template_versions;
DROP FUNCTION template_versions_content_hash();

ALTER TABLE template_versions
  DROP CONSTRAINT template_versions_guard_before_approval,
  DROP CONSTRAINT template_versions_two_person,
  DROP CONSTRAINT template_versions_content_hash,
  DROP CONSTRAINT template_versions_body_is_en_display,
  DROP CONSTRAINT template_versions_forms_shape,
  DROP CONSTRAINT template_versions_slot_types,
  DROP CONSTRAINT templates_sms_no_phi,
  DROP CONSTRAINT template_versions_guard_model_known,
  DROP COLUMN approval_basis,
  DROP COLUMN guard_content_sha256,
  DROP COLUMN content_sha256,
  DROP COLUMN forms,
  DROP COLUMN phi_level,
  DROP COLUMN channels,
  ADD CONSTRAINT template_versions_guard_before_approval
    CHECK (state IN ('draft', 'rejected') OR (guard_verdict = 'safe' AND guard_model_id IS NOT NULL
                                              AND guard_checked_at IS NOT NULL));

ALTER TABLE templates
  ADD COLUMN channel text NOT NULL CHECK (channel IN ('chat', 'web', 'sms', 'voice', 'any')),
  ADD COLUMN language text NOT NULL CHECK (language IN ('en', 'ur')),
  ADD COLUMN phi_level text NOT NULL CHECK (phi_level IN ('none', 'phi')),
  ADD CONSTRAINT templates_sms_no_phi CHECK (channel <> 'sms' OR phi_level = 'none');

DROP FUNCTION template_content_sha256(integer, text[], text, jsonb, jsonb);
DROP FUNCTION template_forms_ok(jsonb, jsonb);
DROP FUNCTION slot_schema_ok(jsonb);
DROP FUNCTION slot_types();
DROP TABLE guard_models;

RESET ROLE;
