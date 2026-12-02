-- SEED PROFILE ONLY (ADR 0010 §9, ADR 0011). NEVER applied in production.
-- Applied by scripts.db.bootstrap.apply_seed_profile (refuses when CLINIC_DEPLOY_PROFILE is
-- 'production'). Idempotent. Removed again by seed_transition_down.sql.
-- The production migration chain (alembic head) never creates this function; migration 0004
-- drops it from databases created before the split.

SET ROLE clinic_owner;
SET search_path = clinic, public;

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
CREATE OR REPLACE FUNCTION seed_transition(p_artifact text, p_to_state text, p_ids uuid[],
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

RESET ROLE;

-- ---------------------------------------------------------------------------------------------
-- SEED-ONLY template approval (ADR 0013 §5; owner decision 2026-12-02: the Python catalog
-- services/safety/templates/catalog.yaml is the seed source via the seed profile).
--   * Approves a draft template version WITHOUT the stage-1 model guard, which does not exist
--     until Phase 5 part 2. The row is labelled approval_basis = 'seed_profile_unguarded'.
--   * Such a version takes effect only while this function exists
--     (clinic.template_version_effective): never in production, where the seed profile is absent.
--   * Operator-only (no EXECUTE grant); synthetic databases only; the approver must be an active
--     clinician; the two-person CHECK and every other constraint still apply.
-- ---------------------------------------------------------------------------------------------
SET ROLE clinic_owner;
SET search_path = clinic, public;

CREATE OR REPLACE FUNCTION seed_approve_template(p_template_version_id uuid, p_actor uuid)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_tv template_versions;
BEGIN
  IF EXISTS (SELECT 1 FROM patients WHERE NOT synthetic) THEN
    RAISE EXCEPTION 'seed_approve_template runs only on synthetic databases';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM users WHERE id = p_actor AND is_active AND role = 'clinician') THEN
    RAISE EXCEPTION 'the seed approver must be an active clinician'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO v_tv FROM template_versions WHERE id = p_template_version_id FOR UPDATE;
  IF v_tv.id IS NULL OR v_tv.state <> 'draft' THEN
    RAISE EXCEPTION 'only a draft template version can be seed-approved'
      USING ERRCODE = 'check_violation';
  END IF;
  UPDATE template_versions SET state = 'superseded'
   WHERE template_id = v_tv.template_id AND state = 'approved';
  UPDATE template_versions
     SET state = 'approved', approved_by = p_actor, approved_at = clock_timestamp(),
         approval_basis = 'seed_profile_unguarded'
   WHERE id = p_template_version_id;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('user', p_actor::text, 'artifact.approved', 'template_version',
          p_template_version_id::text,
          jsonb_build_object('to', 'approved', 'seed', true,
                             'approval_basis', 'seed_profile_unguarded',
                             'content_sha256', v_tv.content_sha256,
                             'label', 'SEED PROFILE: approved WITHOUT the model guard'));
END
$$;
REVOKE EXECUTE ON FUNCTION seed_approve_template(uuid, uuid) FROM PUBLIC;

RESET ROLE;
