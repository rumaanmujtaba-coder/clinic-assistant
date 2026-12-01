-- 0002 synthetic population support (Phase 2 part 2). ADR 0011.
-- Adds the columns/tables the synthetic population needs and a SEED-ONLY transition path that
-- still goes through every CHECK constraint and the artifact_guard trigger.

SET ROLE clinic_owner;
SET search_path = clinic, public;

-- ---------------------------------------------------------------------------------------------
-- Fake identifier patterns (ADR 0011). They can never collide with real ones:
--   phone: +9200 + 8 digits. In international format a Pakistani number never starts with 0
--          after +92 (the trunk 0 is dropped), so "+920..." is not a dialable number.
--   CNIC:  0XXXX-XXXXXXX-X. Real CNICs start with a province code 1-7; 0 is never issued.
-- ---------------------------------------------------------------------------------------------
ALTER TABLE patients
  ADD COLUMN given_name_ur  text,
  ADD COLUMN family_name_ur text,
  ADD COLUMN cnic           text UNIQUE,
  ADD COLUMN city           text,
  ADD COLUMN area           text,
  ADD CONSTRAINT patients_phone_fake_pattern CHECK (phone ~ '^\+9200[0-9]{8}$'),
  ADD CONSTRAINT patients_cnic_fake_pattern  CHECK (cnic ~ '^0[0-9]{4}-[0-9]{7}-[0-9]$');

ALTER TABLE sms_mock_outbox
  ADD CONSTRAINT sms_mock_outbox_fake_number CHECK (to_number ~ '^\+9200[0-9]{8}$');

ALTER TABLE providers
  ADD COLUMN display_name_ur text;

ALTER TABLE encounters
  ADD COLUMN encounter_type  text NOT NULL DEFAULT 'clinic'
             CHECK (encounter_type IN ('clinic', 'telephone', 'walk_in')),
  ADD COLUMN complaint_code  text CHECK (complaint_code ~ '^[a-z_]{2,40}$'),
  ADD COLUMN chief_complaint text;

-- ---------------------------------------------------------------------------------------------
-- Formulary (synthetic, unverified: datasets/formulary/README.md)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE formulary (
  id              text PRIMARY KEY CHECK (id ~ '^F[0-9]{3}$'),
  generic_name    text NOT NULL UNIQUE,
  generic_name_ur text NOT NULL,
  brand_names     text[] NOT NULL DEFAULT '{}',
  brand_names_ur  text[] NOT NULL DEFAULT '{}',
  drug_class      text NOT NULL,
  form            text NOT NULL,
  strengths       text[] NOT NULL CHECK (cardinality(strengths) > 0),
  route           text NOT NULL CHECK (route IN ('oral', 'topical', 'inhaled', 'injection',
                                                 'ophthalmic', 'otic', 'nasal', 'rectal',
                                                 'vaginal', 'sublingual')),
  provenance      text NOT NULL DEFAULT 'synthetic_unverified'
                  CHECK (provenance = 'synthetic_unverified'),
  CHECK (cardinality(brand_names) = cardinality(brand_names_ur))
);

CREATE TABLE vitals (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  encounter_id uuid NOT NULL,
  patient_id   uuid NOT NULL,
  recorded_by  uuid REFERENCES users (id),
  recorded_at  timestamptz NOT NULL,
  systolic     smallint CHECK (systolic BETWEEN 50 AND 260),
  diastolic    smallint CHECK (diastolic BETWEEN 30 AND 160),
  heart_rate   smallint CHECK (heart_rate BETWEEN 25 AND 250),
  resp_rate    smallint CHECK (resp_rate BETWEEN 5 AND 60),
  temp_c       numeric(3, 1) CHECK (temp_c BETWEEN 33 AND 43),
  spo2         smallint CHECK (spo2 BETWEEN 50 AND 100),
  weight_kg    numeric(5, 1) CHECK (weight_kg BETWEEN 1 AND 350),
  height_cm    numeric(4, 1) CHECK (height_cm BETWEEN 30 AND 230),
  FOREIGN KEY (encounter_id, patient_id) REFERENCES encounters (id, patient_id)
);

-- Prescriptions recorded by clinicians (staff-facing record; never patient-facing content).
CREATE TABLE medications (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id    uuid NOT NULL,
  encounter_id  uuid NOT NULL,
  formulary_id  text NOT NULL REFERENCES formulary (id),
  strength      text NOT NULL,
  dose_units    numeric(4, 1) NOT NULL CHECK (dose_units > 0),
  frequency     text NOT NULL CHECK (frequency IN ('od', 'bd', 'tds', 'qid', 'hs', 'prn', 'stat',
                                                   'weekly')),
  duration_days smallint CHECK (duration_days BETWEEN 1 AND 365),
  prescribed_by uuid NOT NULL REFERENCES users (id),
  prescribed_at timestamptz NOT NULL,
  status        text NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'stopped')),
  FOREIGN KEY (encounter_id, patient_id) REFERENCES encounters (id, patient_id)
);

ALTER TABLE orders
  ADD COLUMN resulted_at timestamptz,
  ADD CONSTRAINT orders_resulted_complete CHECK (status <> 'resulted' OR resulted_at IS NOT NULL);

ALTER TABLE results
  ADD COLUMN ref_low  numeric,
  ADD COLUMN ref_high numeric;

-- ---------------------------------------------------------------------------------------------
-- SEED-ONLY transition path (ADR 0011).
--   * No EXECUTE grant to any service role: only an operator (superuser) can call it.
--   * Refuses to run unless the database holds only synthetic patients (always true by CHECK,
--     re-checked here as an explicit guard).
--   * Each actor must hold a role allowed for that transition in artifact_transitions.
--   * Runs as clinic_owner, so the artifact_guard trigger and every CHECK still apply; it sets
--     the same columns clinic_transition sets, but with historical timestamps.
--   * Writes one audit_log entry per row (action 'artifact.<state>', details.seed = true).
-- ---------------------------------------------------------------------------------------------
CREATE FUNCTION seed_transition(p_artifact text, p_to_state text, p_ids uuid[],
                                p_actors uuid[], p_at timestamptz[]) RETURNS integer
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_type  artifact_types;
  v_n     integer;
  v_ts    text := p_to_state || '_at';
  v_human boolean;
  v_roles text[];
BEGIN
  IF EXISTS (SELECT 1 FROM patients WHERE NOT synthetic) THEN
    RAISE EXCEPTION 'seed_transition runs only on synthetic databases';
  END IF;
  IF cardinality(p_ids) <> cardinality(p_actors) OR cardinality(p_ids) <> cardinality(p_at) THEN
    RAISE EXCEPTION 'ids, actors and timestamps must have the same length';
  END IF;
  SELECT * INTO v_type FROM artifact_types WHERE artifact = p_artifact;
  -- Templates are never seeded as approved: they must pass the stage-1 guard (rule 1).
  IF v_type.artifact IS NULL OR p_artifact = 'template_version' THEN
    RAISE EXCEPTION 'seed_transition does not support % -> %', p_artifact, p_to_state;
  END IF;

  -- Every (from_state -> to_state) must be a legal transition, and human transitions need an
  -- actor with an allowed role.
  SELECT bool_or(t.actor = 'human'), max(t.allowed_roles) INTO v_human, v_roles
    FROM artifact_transitions t
   WHERE t.artifact = p_artifact AND t.to_state = p_to_state;
  IF v_human IS NULL THEN
    RAISE EXCEPTION 'no transition to % for %', p_to_state, p_artifact;
  END IF;
  IF v_human AND EXISTS (
       SELECT 1 FROM unnest(p_actors) a(uid)
        WHERE NOT EXISTS (SELECT 1 FROM users u
                           WHERE u.id = a.uid AND u.is_active AND u.role = ANY (v_roles))) THEN
    RAISE EXCEPTION 'every actor must be an active user with role in %', v_roles
      USING ERRCODE = 'insufficient_privilege';
  END IF;

  IF p_to_state = 'approved' THEN
    EXECUTE format(
      'UPDATE %I t SET state = ''approved'', approved_by = x.actor, approved_at = x.at
         FROM unnest($1, $2, $3) AS x(id, actor, at)
        WHERE t.id = x.id AND t.state = ''draft''', v_type.table_name)
      USING p_ids, p_actors, p_at;
  ELSE
    EXECUTE format(
      'UPDATE %I t SET state = $4, %I = x.at
         FROM unnest($1, $2, $3) AS x(id, actor, at)
        WHERE t.id = x.id', v_type.table_name, v_ts)
      USING p_ids, p_actors, p_at, p_to_state;
  END IF;
  GET DIAGNOSTICS v_n = ROW_COUNT;
  IF v_n <> cardinality(p_ids) THEN
    RAISE EXCEPTION 'seed_transition updated % of % rows', v_n, cardinality(p_ids);
  END IF;

  EXECUTE format(
    'INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id,
                            details)
     SELECT CASE WHEN $5 THEN ''user'' ELSE ''system'' END,
            CASE WHEN $5 THEN x.actor::text ELSE ''seed'' END,
            ''artifact.'' || $4, $6, x.id::text, %s,
            jsonb_build_object(''to'', $4, ''seed'', true, ''effective_at'', x.at)
       FROM unnest($1, $2, $3) WITH ORDINALITY AS x(id, actor, at, n)
       JOIN %I t ON t.id = x.id
      ORDER BY x.n',
    CASE WHEN v_type.has_patient THEN 't.patient_id' ELSE 'NULL::uuid' END, v_type.table_name)
    USING p_ids, p_actors, p_at, p_to_state, v_human, p_artifact;
  RETURN v_n;
END
$$;
REVOKE EXECUTE ON FUNCTION seed_transition(text, text, uuid[], uuid[], timestamptz[]) FROM PUBLIC;

-- ---------------------------------------------------------------------------------------------
-- Grants for the new tables
-- ---------------------------------------------------------------------------------------------
GRANT SELECT ON formulary TO clinic_app, clinic_worker;
GRANT SELECT, INSERT, UPDATE ON vitals, medications TO clinic_app;
GRANT SELECT ON vitals, medications TO clinic_worker;

RESET ROLE;
