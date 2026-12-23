-- Reverse 0022 (dev only). Refuses if any visit summary is recorded.
SET ROLE clinic_owner;
SET search_path = clinic, public;
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM visit_summaries) THEN
    RAISE EXCEPTION '0022 down: visit summaries are recorded';
  END IF;
END
$$;
DROP TRIGGER patient_messages_visit_summary ON patient_messages;
DROP FUNCTION patient_message_visit_summary_check();
ALTER TABLE patient_messages DROP COLUMN visit_summary_text_id;
DROP FUNCTION record_visit_summary_check(uuid, text, text, text[], text);
DROP FUNCTION edit_visit_summary_text(uuid, text, text);
DELETE FROM artifact_transitions WHERE artifact = 'visit_summary_text';
DELETE FROM artifact_types WHERE artifact = 'visit_summary_text';
DROP TABLE visit_summary_texts;
DROP FUNCTION visit_summary_text_draft_immutable();
DROP TABLE visit_summaries;
RESET ROLE;
