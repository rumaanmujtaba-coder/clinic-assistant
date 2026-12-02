-- 0005: Phase 5 safety core in the database (ADR 0013).
--   * Templates live in clinic.templates / clinic.template_versions (owner decision 2026-12-02):
--     a version carries its channels, PHI level, typed slot schema and every form
--     (EN display/TTS, UR display in Urdu script, UR TTS in Devanagari).
--   * Approval rules enforced here (stage 1 of the output guard, CLAUDE.md rule 1, H03-C2):
--       - a clinician approves (artifact_transitions, unchanged);
--       - the approver is not the author (two-person rule, ADR 0010 open item);
--       - the guard verdict is `safe`, from a model listed in clinic.guard_models, and covers
--         exactly this content (guard_content_sha256 = content_sha256);
--       - OR the approval basis is `seed_profile_unguarded`, settable only by the seed profile
--         function, and such a version takes effect ONLY while the seed profile is installed
--         (never in production, where it is absent at alembic head).
--   * Slot types are a closed allowlist with no free-text type (H04-C2), checked by CHECK.
--   * Escalation severity gains `review` (nurse review of a denied red-flag term); `urgent` is now
--     same-day clinician review; `emergency` unchanged (ADR 0013 §2).
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM templates) THEN
    RAISE EXCEPTION '0005 reshapes clinic.templates and expects it to be empty';
  END IF;
END
$$;

-- ---------------------------------------------------------------------------------------------
-- Guard models allowed to give stage-1 verdicts. Owner-only writable; EMPTY until the Phase 5
-- part 2 guard service exists, so no production approval is possible before then.
-- ---------------------------------------------------------------------------------------------
CREATE TABLE guard_models (
  model_id text PRIMARY KEY CHECK (length(model_id) BETWEEN 3 AND 120),
  note     text,
  added_at timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------------------------
-- Pure validation functions (IMMUTABLE: they read only their arguments).
-- ---------------------------------------------------------------------------------------------
-- H04-C2: the closed slot-type set; services/safety/slots.py SLOT_TYPES must equal this list
-- (tests/safety/test_h04_free_text_in_slot.py).
CREATE FUNCTION slot_types() RETURNS text[] LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT ARRAY['clinic_name', 'date', 'emergency_number', 'emergency_service', 'otp_code',
                'phone_number', 'provider_name', 'time']::text[] $$;

CREATE FUNCTION slot_schema_ok(p_slots jsonb) RETURNS boolean
  LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$
  SELECT coalesce(jsonb_typeof(p_slots) = 'object'
     AND NOT EXISTS (
       SELECT 1 FROM jsonb_each(p_slots) s(name, typ)
        WHERE s.name !~ '^[a-z0-9_]{1,40}$'
           OR jsonb_typeof(s.typ) IS DISTINCT FROM 'string'
           OR NOT coalesce((s.typ #>> '{}') = ANY (clinic.slot_types()), false)), false)
$$;

-- Forms: exactly EN and UR, each with non-empty display and tts; every form uses exactly the
-- declared slots; UR display is Urdu script; UR TTS is Devanagari with no Arabic script.
CREATE FUNCTION template_forms_ok(p_forms jsonb, p_slots jsonb) RETURNS boolean
  LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$
  SELECT coalesce(jsonb_typeof(p_forms) = 'object'
     AND (SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(p_forms) k)
         IS NOT DISTINCT FROM ARRAY['en', 'ur']
     AND NOT EXISTS (
       SELECT 1
         FROM jsonb_each(p_forms) l(lang, f), unnest(ARRAY['display', 'tts']) AS form(name)
        WHERE jsonb_typeof(f) IS DISTINCT FROM 'object'
           OR jsonb_typeof(f -> form.name) IS DISTINCT FROM 'string'
           OR length(btrim(f ->> form.name)) = 0
           OR coalesce((SELECT array_agg(DISTINCT m[1] ORDER BY m[1])
                          FROM regexp_matches(f ->> form.name, '\{([a-z0-9_]+)\}', 'g') m),
                       '{}')
              IS DISTINCT FROM
              coalesce((SELECT array_agg(k ORDER BY k) FROM jsonb_object_keys(p_slots) k), '{}')
           OR (l.lang = 'ur' AND form.name = 'display' AND (f ->> 'display') !~ '[؀-ۿ]')
           OR (l.lang = 'ur' AND form.name = 'tts'
               AND ((f ->> 'tts') !~ '[ऀ-ॿ]' OR (f ->> 'tts') ~ '[؀-ۿ]'))), false)
$$;

-- Canonical content hash of a version (what the guard verdict and an approval cover).
CREATE FUNCTION template_content_sha256(p_version integer, p_channels text[], p_phi_level text,
                                        p_slots jsonb, p_forms jsonb) RETURNS text
  LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$
  SELECT encode(sha256(convert_to(
           jsonb_build_object('version', p_version, 'channels', to_jsonb(p_channels),
                              'phi_level', p_phi_level, 'slots', p_slots,
                              'forms', p_forms)::text, 'UTF8')), 'hex')
$$;

-- ---------------------------------------------------------------------------------------------
-- Reshape: channels and PHI level move onto the version (they are approved content).
-- ---------------------------------------------------------------------------------------------
ALTER TABLE templates
  DROP CONSTRAINT templates_sms_no_phi,
  DROP COLUMN channel,
  DROP COLUMN language,
  DROP COLUMN phi_level;

ALTER TABLE template_versions
  DROP CONSTRAINT template_versions_guard_before_approval,
  ADD COLUMN channels text[] NOT NULL
    CHECK (cardinality(channels) > 0 AND channels <@ ARRAY['chat', 'web', 'sms', 'voice']::text[]),
  ADD COLUMN phi_level text NOT NULL CHECK (phi_level IN ('none', 'phi')),
  ADD COLUMN forms jsonb NOT NULL,
  ADD COLUMN content_sha256 text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  ADD COLUMN guard_content_sha256 text CHECK (guard_content_sha256 ~ '^[0-9a-f]{64}$'),
  ADD COLUMN approval_basis text CHECK (approval_basis IN ('seed_profile_unguarded')),
  ADD CONSTRAINT template_versions_guard_model_known
    FOREIGN KEY (guard_model_id) REFERENCES guard_models (model_id),
  -- ADR 0008: SMS carries no PHI.
  ADD CONSTRAINT templates_sms_no_phi CHECK (NOT ('sms' = ANY (channels)) OR phi_level = 'none'),
  ADD CONSTRAINT template_versions_slot_types CHECK (coalesce(slot_schema_ok(slot_schema), false)),
  ADD CONSTRAINT template_versions_forms_shape
    CHECK (coalesce(template_forms_ok(forms, slot_schema), false)),
  -- `body` is the EN display form (listing/search); it can never drift from the forms.
  ADD CONSTRAINT template_versions_body_is_en_display
    CHECK (body IS NOT DISTINCT FROM forms #>> '{en,display}'),
  ADD CONSTRAINT template_versions_content_hash
    CHECK (content_sha256 = template_content_sha256(version, channels, phi_level, slot_schema,
                                                    forms)),
  -- Stage 1: an effective version has a `safe` verdict from a known guard model on exactly this
  -- content, unless it was approved by the seed profile (labelled, never in production).
  -- NULL-safe on purpose: a CHECK passes when its expression is NULL.
  ADD CONSTRAINT template_versions_guard_before_approval
    CHECK (coalesce(state IN ('draft', 'rejected')
                    OR approval_basis IS NOT DISTINCT FROM 'seed_profile_unguarded'
                    OR (guard_verdict IS NOT DISTINCT FROM 'safe'
                        AND guard_model_id IS NOT NULL AND guard_checked_at IS NOT NULL
                        AND guard_content_sha256 IS NOT NULL
                        AND guard_content_sha256 IS NOT DISTINCT FROM content_sha256), false)),
  -- Two-person rule: whoever authored a version cannot approve it.
  ADD CONSTRAINT template_versions_two_person
    CHECK (approved_by IS NULL OR created_by IS NULL OR approved_by <> created_by);

-- content_sha256 is always derived by the database (the CHECK above is the backstop).
-- Trigger name sorts before template_versions_guard, so it runs first.
CREATE FUNCTION template_versions_content_hash() RETURNS trigger
  LANGUAGE plpgsql SET search_path = clinic, pg_temp AS
$$
BEGIN
  NEW.content_sha256 := template_content_sha256(NEW.version, NEW.channels, NEW.phi_level,
                                                NEW.slot_schema, NEW.forms);
  RETURN NEW;
END
$$;
CREATE TRIGGER template_versions_content_hash BEFORE INSERT OR UPDATE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION template_versions_content_hash();

-- artifact_guard: also reset guard_content_sha256 when a draft template is edited.
CREATE OR REPLACE FUNCTION artifact_guard() RETURNS trigger
  LANGUAGE plpgsql SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_artifact  text := TG_ARGV[0];
  v_lifecycle text[] := TG_ARGV[1:array_upper(TG_ARGV, 1)];
  v_owner     boolean := (current_user = 'clinic_owner');
  v_new       jsonb;
  v_old       jsonb;
  v_col       text;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION '% rows are never deleted (reject or supersede instead)', v_artifact
      USING ERRCODE = 'insufficient_privilege';
  END IF;

  v_new := to_jsonb(NEW);

  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'draft' THEN
      RAISE EXCEPTION '% must be created as draft', v_artifact USING ERRCODE = 'check_violation';
    END IF;
    FOREACH v_col IN ARRAY v_lifecycle LOOP
      IF v_col <> 'state' AND v_new -> v_col IS NOT NULL AND v_new -> v_col <> 'null'::jsonb THEN
        RAISE EXCEPTION '%.% cannot be set on insert', v_artifact, v_col
          USING ERRCODE = 'insufficient_privilege';
      END IF;
    END LOOP;
    RETURN NEW;
  END IF;

  -- UPDATE
  v_old := to_jsonb(OLD);

  IF NOT v_owner AND (v_new -> 'id') IS DISTINCT FROM (v_old -> 'id') THEN
    RAISE EXCEPTION '%.id is immutable', v_artifact USING ERRCODE = 'insufficient_privilege';
  END IF;

  IF NOT v_owner THEN
    FOREACH v_col IN ARRAY v_lifecycle LOOP
      IF (v_new -> v_col) IS DISTINCT FROM (v_old -> v_col) THEN
        RAISE EXCEPTION '%.% changes only through the approval functions', v_artifact, v_col
          USING ERRCODE = 'insufficient_privilege';
      END IF;
    END LOOP;
  END IF;

  IF NEW.state IS DISTINCT FROM OLD.state AND NOT EXISTS (
       SELECT 1 FROM artifact_transitions t
        WHERE t.artifact = v_artifact AND t.from_state = OLD.state AND t.to_state = NEW.state) THEN
    RAISE EXCEPTION 'illegal % transition % -> %', v_artifact, OLD.state, NEW.state
      USING ERRCODE = 'check_violation';
  END IF;

  IF OLD.state <> 'draft' THEN
    -- H09-C3: content of a non-draft version is immutable; a correction is a new version.
    IF (v_new - v_lifecycle) IS DISTINCT FROM (v_old - v_lifecycle) THEN
      RAISE EXCEPTION 'approved % content is immutable; create a new version', v_artifact
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF (v_new -> 'approved_by') IS DISTINCT FROM (v_old -> 'approved_by')
       OR (v_new -> 'approved_at') IS DISTINCT FROM (v_old -> 'approved_at') THEN
      RAISE EXCEPTION '% approval fields are immutable once set', v_artifact
        USING ERRCODE = 'insufficient_privilege';
    END IF;
  ELSIF TG_TABLE_NAME = 'template_versions' AND NEW.state = 'draft'
        AND (v_new - v_lifecycle) IS DISTINCT FROM (v_old - v_lifecycle) THEN
    -- Editing a draft template invalidates its stage-1 guard verdict.
    NEW := jsonb_populate_record(NEW, '{"guard_verdict": null, "guard_model_id": null,
                                        "guard_checked_at": null,
                                        "guard_content_sha256": null}'::jsonb);
  END IF;

  RETURN NEW;
END
$$;

DROP TRIGGER template_versions_guard ON template_versions;
CREATE TRIGGER template_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('template_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'guard_model_id',
    'guard_verdict', 'guard_checked_at', 'guard_content_sha256', 'approval_basis');

-- ---------------------------------------------------------------------------------------------
-- Effect points: an approved template version takes effect only if its approval basis is valid
-- HERE. A seed-profile approval is valid only while the seed profile is installed.
-- ---------------------------------------------------------------------------------------------
CREATE FUNCTION template_version_effective(p_id uuid) RETURNS boolean
  LANGUAGE sql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
  SELECT EXISTS (
    SELECT 1 FROM template_versions tv
     WHERE tv.id = p_id AND tv.state = 'approved'
       AND (tv.approval_basis IS NULL
            OR (tv.approval_basis = 'seed_profile_unguarded'
                AND to_regprocedure('clinic.seed_approve_template(uuid, uuid)') IS NOT NULL)))
$$;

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
    IF NOT template_version_effective(m.template_version_id) THEN
      RAISE EXCEPTION 'template version is not approved and current'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NOT (m.channel = ANY (tv.channels)) THEN
      RAISE EXCEPTION 'template version is not allowed on channel %', m.channel
        USING ERRCODE = 'check_violation';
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
  IF v_result = 'pass' AND m.kind = 'template'
     AND NOT template_version_effective(m.template_version_id) THEN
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
  IF m.kind = 'template' AND NOT (
       template_version_effective(m.template_version_id)
       AND EXISTS (SELECT 1 FROM template_versions tv
                    WHERE tv.id = m.template_version_id AND tv.phi_level = 'none'
                      AND 'sms' = ANY (tv.channels))) THEN
    RAISE EXCEPTION 'mock SMS template must be approved, current and PHI-free'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$;

-- Stage 1 records the verdict AND the content it covers.
CREATE OR REPLACE FUNCTION record_template_guard(p_template_version_id uuid, p_guard_model_id text,
                                                 p_verdict text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  UPDATE template_versions
     SET guard_model_id = p_guard_model_id, guard_verdict = p_verdict,
         guard_checked_at = clock_timestamp(), guard_content_sha256 = content_sha256
   WHERE id = p_template_version_id AND state = 'draft';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'guard verdicts are recorded on drafts only' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('system', session_user, 'template.guard_verdict', 'template_version',
          p_template_version_id::text,
          jsonb_build_object('verdict', p_verdict, 'guard_model_id', p_guard_model_id,
                             'content_sha256', (SELECT content_sha256 FROM template_versions
                                                 WHERE id = p_template_version_id)));
END
$$;

REVOKE EXECUTE ON FUNCTION template_version_effective(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION template_version_effective(uuid) TO clinic_app, clinic_worker;
GRANT EXECUTE ON FUNCTION slot_types(), slot_schema_ok(jsonb), template_forms_ok(jsonb, jsonb),
  template_content_sha256(integer, text[], text, jsonb, jsonb) TO clinic_app, clinic_worker;
GRANT SELECT ON guard_models TO clinic_app, clinic_worker;

-- ---------------------------------------------------------------------------------------------
-- Escalation severities (ADR 0013 §2): review (nurse) < urgent (same-day clinician) < emergency.
-- ---------------------------------------------------------------------------------------------
ALTER TABLE escalations DROP CONSTRAINT escalations_severity_check;
ALTER TABLE escalations ADD CONSTRAINT escalations_severity_check
  CHECK (severity IN ('review', 'urgent', 'emergency'));

RESET ROLE;
