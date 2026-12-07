-- 0009: non-AI front desk (Phase 6 part 2a, ADR 0021): waitlist offers, staff alert queue,
-- staff-written messages, verified patient web sessions. No AI involved in any of these paths.
SET ROLE clinic_owner;
SET search_path = clinic, public;

-- Appointments booked by a waitlist SMS keyword reply record channel 'sms'.
ALTER TABLE appointments DROP CONSTRAINT appointments_booked_via_check;
ALTER TABLE appointments ADD CONSTRAINT appointments_booked_via_check
  CHECK (booked_via IN ('web', 'chat', 'voice', 'phone', 'front_desk', 'sms'));

-- Waitlist: a specialty (instead of a named provider) may be requested.
ALTER TABLE waitlist ADD COLUMN specialty text;
-- (Provider or specialty is required by the API; the synthetic population has open entries.)

-- One row per offer of a freed slot to one waitlisted patient (ADR 0007 (b)). Lifecycle columns
-- change; every step is also an audit_log entry.
CREATE TABLE waitlist_offers (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  waitlist_id      uuid NOT NULL REFERENCES waitlist (id),
  patient_id       uuid NOT NULL REFERENCES patients (id),
  slot_id          uuid NOT NULL REFERENCES slots (id),
  status           text NOT NULL DEFAULT 'offered'
                   CHECK (status IN ('offered', 'accepted', 'declined', 'expired',
                                     'to_front_desk', 'withdrawn')),
  offered_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
  expires_at       timestamptz NOT NULL,
  responded_at     timestamptz,
  response_channel text CHECK (response_channel IN ('web', 'sms', 'voice', 'system', 'front_desk')),
  appointment_id   uuid REFERENCES appointments (id),
  CHECK (expires_at > offered_at),
  CHECK ((status = 'offered') = (responded_at IS NULL)),
  CHECK (status <> 'accepted' OR appointment_id IS NOT NULL)
);
-- One live offer per slot: offers go to one patient at a time.
CREATE UNIQUE INDEX waitlist_offers_one_live_per_slot ON waitlist_offers (slot_id)
  WHERE status = 'offered';
CREATE INDEX waitlist_offers_patient_idx ON waitlist_offers (patient_id);

-- Front-desk queue items raised by the safety core and the front-desk paths (AlertSink).
-- Append-only: an item is never edited or deleted (acknowledgement comes in part 2b).
CREATE TABLE staff_alerts (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  kind               text NOT NULL CHECK (kind ~ '^[a-z_]{1,40}$'),
  audience           text NOT NULL CHECK (audience IN ('front_desk', 'clinician', 'nurse')),
  severity           text NOT NULL CHECK (severity IN ('emergency', 'urgent', 'review', 'info')),
  session_ref_sha256 text CHECK (session_ref_sha256 ~ '^[0-9a-f]{64}$'),
  patient_id         uuid REFERENCES patients (id),
  reason_codes       text[] NOT NULL CHECK (cardinality(reason_codes) > 0),
  escalation_id      uuid REFERENCES escalations (id),
  created_at         timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX staff_alerts_created_idx ON staff_alerts (created_at);
CREATE TRIGGER staff_alerts_append_only BEFORE UPDATE OR DELETE ON staff_alerts
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER staff_alerts_no_truncate BEFORE TRUNCATE ON staff_alerts
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

-- Staff-written (human) messages to a patient. Always human-authored; never model text. The
-- outbound gate decision is recorded with the message. Append-only.
CREATE TABLE staff_messages (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id       uuid NOT NULL REFERENCES patients (id),
  author_id        uuid NOT NULL REFERENCES users (id),
  body_text        text NOT NULL CHECK (length(btrim(body_text)) BETWEEN 1 AND 1000),
  human_authored   boolean NOT NULL DEFAULT true CHECK (human_authored),
  gate_result      text NOT NULL CHECK (gate_result IN ('pass', 'block', 'error')),
  gate_reason_code text NOT NULL CHECK (gate_reason_code ~ '^[a-z0-9_.]{1,60}$'),
  created_at       timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX staff_messages_patient_idx ON staff_messages (patient_id, created_at);
CREATE TRIGGER staff_messages_append_only BEFORE UPDATE OR DELETE ON staff_messages
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER staff_messages_no_truncate BEFORE TRUNCATE ON staff_messages
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

-- A web session created only after identity verification (MRN/phone + DOB + one-time code),
-- bound to exactly one patient. Only the token hash is stored.
CREATE TABLE patient_web_sessions (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id   uuid NOT NULL REFERENCES patients (id),
  token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
  created_at   timestamptz NOT NULL DEFAULT clock_timestamp(),
  expires_at   timestamptz NOT NULL,
  revoked_at   timestamptz,
  CHECK (expires_at > created_at)
);

GRANT SELECT, INSERT, UPDATE ON waitlist_offers TO clinic_app;
GRANT SELECT, INSERT ON staff_alerts, staff_messages TO clinic_app;
GRANT SELECT, INSERT ON patient_web_sessions TO clinic_app;
GRANT UPDATE (revoked_at) ON patient_web_sessions TO clinic_app;
GRANT SELECT ON waitlist_offers, staff_alerts TO clinic_worker;
GRANT INSERT ON staff_alerts TO clinic_worker;

RESET ROLE;
