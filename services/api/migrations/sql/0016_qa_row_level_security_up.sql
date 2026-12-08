-- 0016: row-level security for the clinician Q&A reader (H06-C1; ADR 0027 §8.1).
-- Owner decision 2026-12-07: the Q&A reader's clinical reads are limited IN THE DATABASE to one
-- patient, in addition to the code filter in services/qa/records.py (which stays).
--
--   * clinic_qa_reader: NOLOGIN role, SELECT only, on exactly the tables the reader queries.
--     clinic_app may SET ROLE to it; services/qa/records.py does so per transaction, together
--     with the transaction-local setting clinic.qa_patient_id.
--   * RLS on every patient-scoped table the reader uses. clinic_qa_reader sees a row only when
--     patient_id equals clinic.qa_patient_id; no / empty setting = no rows; a malformed value
--     is an error (fail closed).
--   * clinic_app and clinic_worker get an unrestricted policy: their access is UNCHANGED (the
--     tables had no RLS before). clinic_owner owns the tables (no FORCE), so SECURITY DEFINER
--     functions and owner-run views are unchanged too.
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clinic_qa_reader') THEN
    CREATE ROLE clinic_qa_reader NOLOGIN NOINHERIT;
  END IF;
END
$$;
GRANT clinic_qa_reader TO clinic_app;

SET ROLE clinic_owner;
SET search_path = clinic, public;

GRANT USAGE ON SCHEMA clinic TO clinic_qa_reader;
-- Reference tables (no patient_id) the reader joins: no RLS needed.
GRANT SELECT ON providers, slots, formulary TO clinic_qa_reader;

GRANT SELECT ON appointments TO clinic_qa_reader;
ALTER TABLE appointments ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON appointments FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON appointments FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON encounters TO clinic_qa_reader;
ALTER TABLE encounters ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON encounters FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON encounters FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON notes TO clinic_qa_reader;
ALTER TABLE notes ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON notes FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON notes FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON note_versions TO clinic_qa_reader;
ALTER TABLE note_versions ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON note_versions FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON note_versions FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON results TO clinic_qa_reader;
ALTER TABLE results ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON results FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON results FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON vitals TO clinic_qa_reader;
ALTER TABLE vitals ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON vitals FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON vitals FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON medications TO clinic_qa_reader;
ALTER TABLE medications ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON medications FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON medications FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON orders TO clinic_qa_reader;
ALTER TABLE orders ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON orders FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON orders FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON follow_ups TO clinic_qa_reader;
ALTER TABLE follow_ups ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON follow_ups FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON follow_ups FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

GRANT SELECT ON referrals TO clinic_qa_reader;
ALTER TABLE referrals ENABLE ROW LEVEL SECURITY;
CREATE POLICY services_unrestricted ON referrals FOR ALL TO clinic_app, clinic_worker
  USING (true) WITH CHECK (true);
CREATE POLICY qa_one_patient ON referrals FOR SELECT TO clinic_qa_reader
  USING (patient_id = nullif(current_setting('clinic.qa_patient_id', true), '')::uuid);

RESET ROLE;
