-- 0016 down: remove the Q&A reader's row-level security. The role is cluster-wide and is kept
-- (like the roles of 0001); only its grants in this database are removed.
SET ROLE clinic_owner;
SET search_path = clinic, public;


DROP POLICY IF EXISTS qa_one_patient ON appointments;
DROP POLICY IF EXISTS services_unrestricted ON appointments;
ALTER TABLE appointments DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON appointments FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON encounters;
DROP POLICY IF EXISTS services_unrestricted ON encounters;
ALTER TABLE encounters DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON encounters FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON notes;
DROP POLICY IF EXISTS services_unrestricted ON notes;
ALTER TABLE notes DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON notes FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON note_versions;
DROP POLICY IF EXISTS services_unrestricted ON note_versions;
ALTER TABLE note_versions DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON note_versions FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON results;
DROP POLICY IF EXISTS services_unrestricted ON results;
ALTER TABLE results DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON results FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON vitals;
DROP POLICY IF EXISTS services_unrestricted ON vitals;
ALTER TABLE vitals DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON vitals FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON medications;
DROP POLICY IF EXISTS services_unrestricted ON medications;
ALTER TABLE medications DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON medications FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON orders;
DROP POLICY IF EXISTS services_unrestricted ON orders;
ALTER TABLE orders DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON orders FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON follow_ups;
DROP POLICY IF EXISTS services_unrestricted ON follow_ups;
ALTER TABLE follow_ups DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON follow_ups FROM clinic_qa_reader;

DROP POLICY IF EXISTS qa_one_patient ON referrals;
DROP POLICY IF EXISTS services_unrestricted ON referrals;
ALTER TABLE referrals DISABLE ROW LEVEL SECURITY;
REVOKE SELECT ON referrals FROM clinic_qa_reader;

REVOKE SELECT ON providers, slots, formulary FROM clinic_qa_reader;
REVOKE USAGE ON SCHEMA clinic FROM clinic_qa_reader;
RESET ROLE;
-- clinic_app keeps its (cluster-wide) membership: other databases on this cluster may be at 0016.
