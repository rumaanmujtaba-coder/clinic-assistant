SET search_path = clinic, public;
DROP INDEX IF EXISTS patients_phone_idx, encounters_patient_started_idx, notes_encounter_idx,
  appointments_slot_idx, appointments_patient_idx, results_patient_code_observed_idx,
  orders_patient_idx, orders_pending_idx, follow_ups_open_due_idx, follow_ups_patient_idx,
  vitals_encounter_idx, medications_encounter_idx, medications_patient_idx, referrals_patient_idx,
  waitlist_patient_idx, audit_log_entity_idx;
