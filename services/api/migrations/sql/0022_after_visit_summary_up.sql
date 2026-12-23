-- 0022 clinician-approved bilingual after-visit summary (own feature 2, ADR 0007 (a), ADR 0034).
--
-- visit_summaries: one row per AI draft run for an encounter (append-only). It pins the source:
--   the APPROVED note version, the database facts used (visit date, clinician, tests ordered by
--   name, referral specialties, approved follow-ups, the next appointment) and the model id /
--   prompt version (rule 4).
-- visit_summary_texts: one row per language (en, ur). Each language is its own clinical artifact
--   (rule 3): draft -> approved | rejected, enforced here, approver + timestamp per language.
--   * The service role has NO UPDATE grant: a draft changes only through the SECURITY DEFINER
--     functions below (edit by a clinician; record the content check) and clinic_transition().
--   * An approved text must carry a PASSING content check (deterministic checks + guard B) on
--     its EXACT body (sha256), so an edit after the check, a blocked draft or a missing check
--     can never be approved, whatever the caller (CHECK below).
--   * draft_body keeps the AI draft as written (effort metric: edit distance), immutable.
-- patient_messages.visit_summary_text_id: delivery of an approved language. A trigger refuses a
--   linked message unless its text is approved, for the same patient, with the same body, at
--   insert AND at every later state change (point of effect, H09-C2). The patient endpoint shows
--   only linked messages that were sent through the gate and whose text is approved.
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.
SET ROLE clinic_owner;
SET search_path = clinic, public;

CREATE TABLE visit_summaries (
  id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id      uuid NOT NULL REFERENCES patients (id),
  encounter_id    uuid NOT NULL,
  note_version_id uuid NOT NULL REFERENCES note_versions (id),
  facts           jsonb NOT NULL CHECK (jsonb_typeof(facts) = 'object'),
  dropped_steps   integer NOT NULL DEFAULT 0 CHECK (dropped_steps >= 0),
  model_id        text NOT NULL,
  prompt_version  text NOT NULL,
  source_links    jsonb NOT NULL CHECK (jsonb_typeof(source_links) = 'array'
                                        AND jsonb_array_length(source_links) > 0),
  requested_by    uuid NOT NULL REFERENCES users (id),
  created_at      timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (id, patient_id),
  FOREIGN KEY (encounter_id, patient_id) REFERENCES encounters (id, patient_id)
);
CREATE INDEX visit_summaries_encounter_idx ON visit_summaries (encounter_id);
CREATE TRIGGER visit_summaries_append_only BEFORE UPDATE OR DELETE ON visit_summaries
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER visit_summaries_no_truncate BEFORE TRUNCATE ON visit_summaries
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

CREATE TABLE visit_summary_texts (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  summary_id        uuid NOT NULL,
  patient_id        uuid NOT NULL,
  language          text NOT NULL CHECK (language IN ('en', 'ur')),
  body              text NOT NULL CHECK (length(body) BETWEEN 1 AND 4000),
  draft_body        text NOT NULL,
  edited_by         uuid REFERENCES users (id),
  edited_at         timestamptz,
  check_result      text CHECK (check_result IN ('pass', 'block')),
  check_reason_code text CHECK (check_reason_code ~ '^[a-z0-9_.]{1,60}$'),
  check_codes       text[],
  check_body_sha256 text CHECK (check_body_sha256 ~ '^[0-9a-f]{64}$'),
  checked_at        timestamptz,
  state             text NOT NULL DEFAULT 'draft'
                    CHECK (state IN ('draft', 'approved', 'rejected')),
  origin            text NOT NULL CHECK (origin = 'ai'),
  created_by        uuid REFERENCES users (id),
  approved_by       uuid REFERENCES users (id),
  approved_at       timestamptz,
  rejected_by       uuid REFERENCES users (id),
  rejected_at       timestamptz,
  rejection_reason  text,
  model_id          text NOT NULL,
  prompt_version    text NOT NULL,
  source_links      jsonb NOT NULL,
  created_at        timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (summary_id, language),
  FOREIGN KEY (summary_id, patient_id) REFERENCES visit_summaries (id, patient_id),
  CONSTRAINT visit_summary_texts_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  -- Rule 1 / H03-C14: approval only on a passing check of exactly this body.
  CONSTRAINT visit_summary_texts_approved_needs_passing_check
    CHECK (state IN ('draft', 'rejected')
           OR (check_result = 'pass' AND checked_at IS NOT NULL
               AND check_body_sha256 = encode(sha256(convert_to(body, 'UTF8')), 'hex'))),
  CONSTRAINT visit_summary_texts_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT visit_summary_texts_ai_provenance
    CHECK (jsonb_typeof(source_links) = 'array' AND jsonb_array_length(source_links) > 0),
  CONSTRAINT visit_summary_texts_edit_complete CHECK ((edited_by IS NULL) = (edited_at IS NULL))
);
CREATE TRIGGER visit_summary_texts_guard BEFORE INSERT OR UPDATE OR DELETE ON visit_summary_texts
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('visit_summary_text', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'edited_by', 'edited_at',
    'check_result', 'check_reason_code', 'check_codes', 'check_body_sha256', 'checked_at');
CREATE TRIGGER visit_summary_texts_no_truncate BEFORE TRUNCATE ON visit_summary_texts
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

-- draft_body is the AI's text as drafted: never changed (only body is edited, by a clinician).
CREATE FUNCTION visit_summary_text_draft_immutable() RETURNS trigger
  LANGUAGE plpgsql SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.body IS DISTINCT FROM NEW.draft_body THEN
      RAISE EXCEPTION 'a visit summary text starts as the AI draft' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;
  IF NEW.draft_body IS DISTINCT FROM OLD.draft_body OR NEW.language IS DISTINCT FROM OLD.language
     OR NEW.summary_id IS DISTINCT FROM OLD.summary_id
     OR NEW.patient_id IS DISTINCT FROM OLD.patient_id THEN
    RAISE EXCEPTION 'visit summary draft_body, language, summary and patient are immutable'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER visit_summary_texts_draft_immutable BEFORE INSERT OR UPDATE ON visit_summary_texts
  FOR EACH ROW EXECUTE FUNCTION visit_summary_text_draft_immutable();

INSERT INTO artifact_types (artifact, table_name, parent_column, has_patient) VALUES
  ('visit_summary_text', 'visit_summary_texts', NULL, true);
INSERT INTO artifact_transitions (artifact, from_state, to_state, actor, allowed_roles) VALUES
  ('visit_summary_text', 'draft', 'approved', 'human', '{clinician}'),
  ('visit_summary_text', 'draft', 'rejected', 'human', '{clinician}');

-- A clinician edits a DRAFT text. The previous check no longer matches the body (sha256), so the
-- text must be checked again before it can be approved. Audited (hash of the new body only).
CREATE FUNCTION edit_visit_summary_text(p_text_id uuid, p_session_token text, p_body text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
  t      visit_summary_texts;
BEGIN
  v_user := actor_from_session(p_session_token);
  IF v_user.role <> 'clinician' THEN
    RAISE EXCEPTION 'only a clinician can edit a visit summary' USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO t FROM visit_summary_texts WHERE id = p_text_id FOR UPDATE;
  IF t.id IS NULL THEN
    RAISE EXCEPTION 'visit summary text not found' USING ERRCODE = 'no_data_found';
  END IF;
  IF t.state <> 'draft' THEN
    RAISE EXCEPTION 'only a draft can be edited' USING ERRCODE = 'check_violation';
  END IF;
  IF p_body IS NULL OR length(btrim(p_body)) = 0 THEN
    RAISE EXCEPTION 'empty body' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE visit_summary_texts
     SET body = p_body, edited_by = v_user.id, edited_at = clock_timestamp(),
         check_result = NULL, check_reason_code = NULL, check_codes = NULL,
         check_body_sha256 = NULL, checked_at = NULL
   WHERE id = p_text_id;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('user', v_user.id::text, 'visit_summary.edited', 'visit_summary_text', p_text_id::text,
          t.patient_id,
          jsonb_build_object('language', t.language, 'role', v_user.role,
                             'body_sha256', encode(sha256(convert_to(p_body, 'UTF8')), 'hex')));
END
$$;

-- Records the content check (deterministic checks + guard B) of a DRAFT text. The hash must be
-- the current body's: a check of an older body is refused.
CREATE FUNCTION record_visit_summary_check(p_text_id uuid, p_result text, p_reason_code text,
                                           p_codes text[], p_body_sha256 text)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  t visit_summary_texts;
BEGIN
  SELECT * INTO t FROM visit_summary_texts WHERE id = p_text_id FOR UPDATE;
  IF t.id IS NULL OR t.state <> 'draft' THEN
    RAISE EXCEPTION 'checks are recorded on drafts only' USING ERRCODE = 'check_violation';
  END IF;
  IF p_body_sha256 IS DISTINCT FROM encode(sha256(convert_to(t.body, 'UTF8')), 'hex') THEN
    RAISE EXCEPTION 'the check is not of the current body' USING ERRCODE = 'check_violation';
  END IF;
  IF p_result NOT IN ('pass', 'block') THEN
    RAISE EXCEPTION 'bad check result' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE visit_summary_texts
     SET check_result = p_result, check_reason_code = p_reason_code,
         check_codes = coalesce(p_codes, '{}'), check_body_sha256 = p_body_sha256,
         checked_at = clock_timestamp()
   WHERE id = p_text_id;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('system', session_user, 'visit_summary.checked', 'visit_summary_text', p_text_id::text,
          t.patient_id,
          jsonb_build_object('language', t.language, 'result', p_result,
                             'reason_code', p_reason_code, 'codes', to_jsonb(coalesce(p_codes, '{}')),
                             'body_sha256', p_body_sha256));
END
$$;

-- Delivery link: an after-visit-summary message carries exactly an approved text.
ALTER TABLE patient_messages ADD COLUMN visit_summary_text_id uuid REFERENCES visit_summary_texts (id);

CREATE FUNCTION patient_message_visit_summary_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  t visit_summary_texts;
BEGIN
  IF NEW.visit_summary_text_id IS NULL THEN
    -- Not a delivery of a visit summary text. (A legacy after_visit_summary message without a
    -- link is never shown to a patient: the patient endpoint reads only linked, approved texts.)
    RETURN NEW;
  END IF;
  IF NEW.kind <> 'after_visit_summary' THEN
    RAISE EXCEPTION 'only an after-visit summary links a visit summary text'
      USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO t FROM visit_summary_texts WHERE id = NEW.visit_summary_text_id;
  IF t.id IS NULL OR t.state <> 'approved' THEN
    RAISE EXCEPTION 'an after-visit summary needs an approved text for its language'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF t.patient_id IS DISTINCT FROM NEW.patient_id OR t.body IS DISTINCT FROM NEW.body_text THEN
    RAISE EXCEPTION 'the after-visit summary message must carry its approved text unchanged'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER patient_messages_visit_summary BEFORE INSERT OR UPDATE ON patient_messages
  FOR EACH ROW EXECUTE FUNCTION patient_message_visit_summary_check();

GRANT SELECT, INSERT ON visit_summaries, visit_summary_texts TO clinic_app;
GRANT EXECUTE ON FUNCTION edit_visit_summary_text(uuid, text, text),
                          record_visit_summary_check(uuid, text, text, text[], text)
  TO clinic_app;

RESET ROLE;
