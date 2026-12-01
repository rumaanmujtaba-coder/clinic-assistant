-- 0003 indexes for the main access paths (Phase 2 scale check, ADR 0011).
-- Evidence: eval/results/scale/ (EXPLAIN ANALYZE + p50/p95 over 1,000 runs at 50k/500k).
SET ROLE clinic_owner;
SET search_path = clinic, public;

-- Patient lookup: MRN is already UNIQUE; phone lookup needs its own index.
CREATE INDEX patients_phone_idx ON patients (phone);
-- Encounter history, newest first.
CREATE INDEX encounters_patient_started_idx ON encounters (patient_id, started_at DESC);
CREATE INDEX notes_encounter_idx ON notes (encounter_id);
-- Provider day schedule: slots (provider_id, starts_at) is already UNIQUE; join to appointments.
CREATE INDEX appointments_slot_idx ON appointments (slot_id);
CREATE INDEX appointments_patient_idx ON appointments (patient_id);
-- Lab trend for one patient and one analyte.
CREATE INDEX results_patient_code_observed_idx ON results (patient_id, code, observed_at);
CREATE INDEX orders_patient_idx ON orders (patient_id);
CREATE INDEX orders_pending_idx ON orders (ordered_at) WHERE status = 'ordered';
-- Open follow-ups / overdue list (partial: only open states).
CREATE INDEX follow_ups_open_due_idx ON follow_ups (due_date) WHERE state IN ('approved', 'scheduled');
CREATE INDEX follow_ups_patient_idx ON follow_ups (patient_id);
-- Foreign keys on large child tables (joins and cascading checks).
CREATE INDEX vitals_encounter_idx ON vitals (encounter_id);
CREATE INDEX medications_encounter_idx ON medications (encounter_id);
CREATE INDEX medications_patient_idx ON medications (patient_id);
CREATE INDEX referrals_patient_idx ON referrals (patient_id);
CREATE INDEX waitlist_patient_idx ON waitlist (patient_id);
CREATE INDEX audit_log_entity_idx ON audit_log (entity_type, entity_id);

RESET ROLE;
