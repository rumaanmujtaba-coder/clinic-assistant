SET search_path = clinic, public;
DROP FUNCTION IF EXISTS seed_transition(text, text, uuid[], uuid[], timestamptz[]);
DROP TABLE IF EXISTS medications, vitals, formulary;
ALTER TABLE results DROP COLUMN IF EXISTS ref_low, DROP COLUMN IF EXISTS ref_high;
ALTER TABLE orders DROP CONSTRAINT IF EXISTS orders_resulted_complete,
  DROP COLUMN IF EXISTS resulted_at;
ALTER TABLE encounters DROP COLUMN IF EXISTS encounter_type, DROP COLUMN IF EXISTS complaint_code,
  DROP COLUMN IF EXISTS chief_complaint;
ALTER TABLE providers DROP COLUMN IF EXISTS display_name_ur;
ALTER TABLE sms_mock_outbox DROP CONSTRAINT IF EXISTS sms_mock_outbox_fake_number;
ALTER TABLE patients DROP CONSTRAINT IF EXISTS patients_phone_fake_pattern,
  DROP CONSTRAINT IF EXISTS patients_cnic_fake_pattern,
  DROP COLUMN IF EXISTS given_name_ur, DROP COLUMN IF EXISTS family_name_ur,
  DROP COLUMN IF EXISTS cnic, DROP COLUMN IF EXISTS city, DROP COLUMN IF EXISTS area;
