-- 0002 synthetic population support (Phase 2 part 2). ADR 0011.
-- Adds the columns/tables the synthetic population needs. The seed-only transition path is a
-- separate seed profile (services/api/migrations/seed/), never applied in production.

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

-- The SEED-ONLY transition path (clinic.seed_transition) is NOT part of the production
-- migration chain. It lives in services/api/migrations/seed/ and is applied only by the
-- seed profile (scripts.db.bootstrap --seed-profile). ADR 0010 §9, ADR 0011.

-- ---------------------------------------------------------------------------------------------
-- Grants for the new tables
-- ---------------------------------------------------------------------------------------------
GRANT SELECT ON formulary TO clinic_app, clinic_worker;
GRANT SELECT, INSERT, UPDATE ON vitals, medications TO clinic_app;
GRANT SELECT ON vitals, medications TO clinic_worker;

RESET ROLE;
