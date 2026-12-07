-- Reverse 0011 (dev only). Refuses if any intake answer, offer or intake triage was recorded.
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM intake_answers) OR EXISTS (SELECT 1 FROM chat_offers)
     OR EXISTS (SELECT 1 FROM triage_results WHERE patient_id IS NULL OR replaces IS NOT NULL) THEN
    RAISE EXCEPTION '0011 down: intake answers, offers or intake triage results are recorded';
  END IF;
END
$$;

DROP TABLE chat_offers;
DROP TABLE intake_answers;
DROP FUNCTION confirm_triage(uuid, text, text, text);
DROP TRIGGER triage_results_urgency_floor ON triage_results;
DROP FUNCTION triage_urgency_floor();
DROP FUNCTION triage_floor(text, uuid);
DROP FUNCTION triage_level_rank(text);
DROP INDEX triage_results_intake_ref;
ALTER TABLE triage_results DROP COLUMN replaces;
ALTER TABLE triage_results DROP CONSTRAINT triage_results_subject;
ALTER TABLE triage_results ALTER COLUMN patient_id SET NOT NULL;

RESET ROLE;
