-- 0006: Phase 5 part 2 template approval (ADR 0018; ADR 0016 §9; CLAUDE.md rules 1, 3, 4, 15).
--   * Guard B (the shared 30B with the approval safety prompt) can be registered as a stage-1
--     guard model by the operator (not by this migration). Its id pins model, revision AND prompt
--     version: a new prompt needs a new row.
--   * The optional second verdict (A = Qwen3Guard-Gen-4B, owner-gated each time) is recorded on
--     the draft version by record_template_second_verdict(): the A verdict when it ran, or the
--     note "second verdict (A): not run — owner declined/not requested".
--   * When A ran, approval needs `safe` from A too (CHECK, NULL-safe).
--   * Both columns are lifecycle columns: set only through the function, reset when a draft is
--     edited, immutable once approved (artifact_guard).
SET ROLE clinic_owner;
SET search_path = clinic, public;

-- Guard B is NOT registered here: clinic.guard_models stays empty at alembic head (H03-C2), and
-- registering a guard model is an explicit, audited operator/owner action
-- (`python -m services.approval_tool.approve --register-guard-b`, ADR 0018 §3).

ALTER TABLE template_versions
  ADD COLUMN second_verdict text
    CHECK (second_verdict IN ('safe', 'unsafe', 'controversial', 'error')),
  ADD COLUMN second_verdict_note text
    CHECK (second_verdict_note IS NULL OR length(second_verdict_note) BETWEEN 3 AND 200),
  -- A second verdict that ran must be safe for the version to be approved (NULL-safe).
  ADD CONSTRAINT template_versions_second_verdict_safe
    CHECK (coalesce(state NOT IN ('approved', 'superseded')
                    OR second_verdict IS NULL OR second_verdict = 'safe', false)),
  -- A note always accompanies a recorded verdict.
  ADD CONSTRAINT template_versions_second_verdict_noted
    CHECK (second_verdict IS NULL OR second_verdict_note IS NOT NULL);

-- Editing a draft template also clears the second verdict (as it clears the stage-1 verdict).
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
    IF TG_TABLE_NAME = 'template_versions'
       AND ((v_new -> 'second_verdict') IS DISTINCT FROM (v_old -> 'second_verdict')
            OR (v_new -> 'second_verdict_note') IS DISTINCT FROM (v_old -> 'second_verdict_note')
            OR (v_new -> 'guard_verdict') IS DISTINCT FROM (v_old -> 'guard_verdict')) THEN
      RAISE EXCEPTION '% verdicts are immutable once out of draft', v_artifact
        USING ERRCODE = 'insufficient_privilege';
    END IF;
  ELSIF TG_TABLE_NAME = 'template_versions' AND NEW.state = 'draft'
        AND (v_new - v_lifecycle) IS DISTINCT FROM (v_old - v_lifecycle) THEN
    -- Editing a draft template invalidates its stage-1 guard verdict and its second verdict.
    NEW := jsonb_populate_record(NEW, '{"guard_verdict": null, "guard_model_id": null,
                                        "guard_checked_at": null,
                                        "guard_content_sha256": null,
                                        "second_verdict": null,
                                        "second_verdict_note": null}'::jsonb);
  END IF;

  RETURN NEW;
END
$$;

DROP TRIGGER template_versions_guard ON template_versions;
CREATE TRIGGER template_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('template_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'guard_model_id',
    'guard_verdict', 'guard_checked_at', 'guard_content_sha256', 'approval_basis',
    'second_verdict', 'second_verdict_note');

-- Second verdict (A) or the "not run" note, on drafts only, audited.
CREATE FUNCTION record_template_second_verdict(p_template_version_id uuid, p_verdict text,
                                               p_note text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF p_note IS NULL OR length(btrim(p_note)) < 3 THEN
    RAISE EXCEPTION 'a second-verdict record needs a note' USING ERRCODE = 'check_violation';
  END IF;
  UPDATE template_versions
     SET second_verdict = p_verdict, second_verdict_note = p_note
   WHERE id = p_template_version_id AND state = 'draft';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'second verdicts are recorded on drafts only'
      USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('system', session_user, 'template.second_verdict', 'template_version',
          p_template_version_id::text,
          jsonb_build_object('verdict', p_verdict, 'note', p_note,
                             'content_sha256', (SELECT content_sha256 FROM template_versions
                                                 WHERE id = p_template_version_id)));
END
$$;

REVOKE EXECUTE ON FUNCTION record_template_second_verdict(uuid, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION record_template_second_verdict(uuid, text, text)
  TO clinic_app, clinic_worker;

RESET ROLE;
