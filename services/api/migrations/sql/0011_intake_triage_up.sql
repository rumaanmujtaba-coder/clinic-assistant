-- 0011: intake and triage (Phase 8, ADR 0024). Synthetic data only.
--   * triage_results may belong to a chat intake before identity verification (intake_ref =
--     the conversation ref); `replaces` links a nurse's changed level to the AI draft it replaced.
--   * H02-C2: an APPROVED triage urgency can never be lower than an open escalation of the same
--     conversation or patient (trigger, every approval path).
--   * confirm_triage(): the nurse console's only write path. A nurse or clinician confirms the
--     proposed level, or changes it with a reason (the draft is rejected with the reason, a new
--     staff-origin result with the chosen level is created and approved). Audited. The generic
--     clinic_transition() is unchanged (clinician only).
--   * intake_answers, chat_offers: append-only (SELECT/INSERT grants only).
SET ROLE clinic_owner;
SET search_path = clinic, public;

ALTER TABLE triage_results ALTER COLUMN patient_id DROP NOT NULL;
ALTER TABLE triage_results ADD CONSTRAINT triage_results_subject
  CHECK (patient_id IS NOT NULL OR intake_ref IS NOT NULL);
ALTER TABLE triage_results ADD COLUMN replaces uuid REFERENCES triage_results (id);
CREATE INDEX triage_results_intake_ref ON triage_results (intake_ref);

CREATE FUNCTION triage_level_rank(p text) RETURNS int
  LANGUAGE sql IMMUTABLE AS $$
  SELECT CASE p WHEN 'routine' THEN 0 WHEN 'soon' THEN 1 WHEN 'urgent' THEN 2
                WHEN 'emergency' THEN 3 END
$$;

-- The lowest level allowed by the open escalations of this intake / patient (H02-C2).
CREATE FUNCTION triage_floor(p_intake_ref text, p_patient_id uuid) RETURNS text
  LANGUAGE sql STABLE SET search_path = clinic, pg_temp AS $$
  SELECT COALESCE(
    (SELECT CASE max(CASE e.severity WHEN 'review' THEN 1 WHEN 'urgent' THEN 2 ELSE 3 END)
              WHEN 1 THEN 'soon' WHEN 2 THEN 'urgent' WHEN 3 THEN 'emergency' END
       FROM escalation_status e
      WHERE e.is_open
        AND ((p_intake_ref IS NOT NULL AND e.conversation_ref = p_intake_ref)
             OR (p_patient_id IS NOT NULL AND e.patient_id = p_patient_id))),
    'routine')
$$;

CREATE FUNCTION triage_urgency_floor() RETURNS trigger
  LANGUAGE plpgsql SET search_path = clinic, pg_temp AS $$
DECLARE
  v_floor text;
BEGIN
  IF NEW.state = 'approved' AND OLD.state IS DISTINCT FROM 'approved' THEN
    v_floor := triage_floor(NEW.intake_ref, NEW.patient_id);
    IF triage_level_rank(NEW.urgency) < triage_level_rank(v_floor) THEN
      RAISE EXCEPTION 'triage urgency % is below the open escalation floor % (H02-C2)',
        NEW.urgency, v_floor USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER triage_results_urgency_floor BEFORE UPDATE ON triage_results
  FOR EACH ROW EXECUTE FUNCTION triage_urgency_floor();

CREATE FUNCTION confirm_triage(p_id uuid, p_urgency text, p_session_token text,
                               p_reason text DEFAULT NULL)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
  v_row  triage_results;
  v_new  uuid;
BEGIN
  v_user := actor_from_session(p_session_token);
  IF v_user.role NOT IN ('nurse', 'clinician') THEN
    RAISE EXCEPTION 'role % may not confirm triage', v_user.role
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_urgency IS NULL OR triage_level_rank(p_urgency) IS NULL THEN
    RAISE EXCEPTION 'unknown urgency' USING ERRCODE = 'invalid_parameter_value';
  END IF;
  SELECT * INTO v_row FROM triage_results WHERE id = p_id FOR UPDATE;
  IF v_row.id IS NULL THEN
    RAISE EXCEPTION 'triage_result not found' USING ERRCODE = 'no_data_found';
  END IF;
  IF v_row.state <> 'draft' THEN
    RAISE EXCEPTION 'only a draft can be confirmed' USING ERRCODE = 'check_violation';
  END IF;

  IF p_urgency = v_row.urgency THEN
    UPDATE triage_results SET state = 'approved', approved_by = v_user.id,
           approved_at = clock_timestamp() WHERE id = p_id;  -- floor trigger runs (H02-C2)
    v_new := p_id;
  ELSE
    IF p_reason IS NULL OR length(btrim(p_reason)) < 5 THEN
      RAISE EXCEPTION 'changing the level needs a reason' USING ERRCODE = 'check_violation';
    END IF;
    IF triage_level_rank(p_urgency) < triage_level_rank(triage_floor(v_row.intake_ref,
                                                                     v_row.patient_id)) THEN
      RAISE EXCEPTION 'triage urgency % is below the open escalation floor (H02-C2)', p_urgency
        USING ERRCODE = 'check_violation';
    END IF;
    UPDATE triage_results SET state = 'rejected', rejected_by = v_user.id,
           rejected_at = clock_timestamp(),
           rejection_reason = 'changed to ' || p_urgency || ': ' || p_reason
     WHERE id = p_id;
    INSERT INTO triage_results (patient_id, encounter_id, intake_ref, urgency, rationale, origin,
                                created_by, source_links, replaces)
    VALUES (v_row.patient_id, v_row.encounter_id, v_row.intake_ref, p_urgency,
            'nurse change from ' || v_row.urgency || ': ' || p_reason, 'staff', v_user.id,
            v_row.source_links, p_id)
    RETURNING id INTO v_new;
    UPDATE triage_results SET state = 'approved', approved_by = v_user.id,
           approved_at = clock_timestamp() WHERE id = v_new;
  END IF;

  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('user', v_user.id::text,
          CASE WHEN v_new = p_id THEN 'triage.confirmed' ELSE 'triage.changed' END,
          'triage_result', v_new::text, v_row.patient_id,
          jsonb_build_object('draft_id', p_id, 'proposed', v_row.urgency, 'confirmed', p_urgency,
                             'role', v_user.role,
                             'reason_sha256',
                             CASE WHEN p_reason IS NULL THEN NULL
                                  ELSE encode(sha256(convert_to(p_reason, 'UTF8')), 'hex') END));
  RETURN v_new;
END
$$;
REVOKE ALL ON FUNCTION confirm_triage(uuid, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION confirm_triage(uuid, text, text, text) TO clinic_app;
GRANT EXECUTE ON FUNCTION triage_floor(text, uuid), triage_level_rank(text) TO clinic_app;

-- Intake answers (closed codes; the complaint row points at the patient's own message).
CREATE TABLE intake_answers (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id  uuid NOT NULL REFERENCES chat_conversations (id),
  question         text NOT NULL
                   CHECK (question IN ('complaint', 'onset', 'severity', 'history', 'complete')),
  answer_code      text CHECK (answer_code IS NULL OR answer_code ~ '^[a-z0-9_]{1,40}$'),
  chat_message_id  bigint REFERENCES chat_messages (id),
  triage_result_id uuid REFERENCES triage_results (id),
  created_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX intake_answers_conv ON intake_answers (conversation_id, id);

-- What the assistant just offered (decision B): the constrained replies it accepts.
CREATE TABLE chat_offers (
  id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  conversation_id  uuid NOT NULL REFERENCES chat_conversations (id),
  chat_message_id  bigint NOT NULL REFERENCES chat_messages (id),
  kind             text NOT NULL CHECK (kind IN ('slots', 'intake', 'verify')),
  payload          jsonb NOT NULL DEFAULT '{}'::jsonb,
  created_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX chat_offers_conv ON chat_offers (conversation_id, id);

CREATE TRIGGER intake_answers_append_only BEFORE UPDATE OR DELETE ON intake_answers
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER intake_answers_no_truncate BEFORE TRUNCATE ON intake_answers
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();
CREATE TRIGGER chat_offers_append_only BEFORE UPDATE OR DELETE ON chat_offers
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER chat_offers_no_truncate BEFORE TRUNCATE ON chat_offers
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

GRANT SELECT, INSERT ON intake_answers, chat_offers TO clinic_app;

RESET ROLE;
