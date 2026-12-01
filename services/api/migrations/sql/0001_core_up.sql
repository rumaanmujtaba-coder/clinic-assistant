-- 0001 core schema (Phase 2). ADR 0010. Synthetic data only (CLAUDE.md rule 6).
--
-- Enforcement lives HERE, not only in application code:
--   * draft -> approved: CHECK constraints (effective state => approver + timestamp) and the
--     artifact_guard trigger (legal transitions only; lifecycle columns writable only by the
--     clinic_owner role, i.e. through SECURITY DEFINER functions; approved content immutable).
--   * escalations: append-only; a resolution is a new row by an active clinician with a reason.
--   * audit_log: append-only, hash-chained; the app role may only INSERT.
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.

-- ---------------------------------------------------------------------------------------------
-- Roles (cluster-wide). Created NOLOGIN; scripts/db/bootstrap.py grants LOGIN + password.
-- ---------------------------------------------------------------------------------------------
DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clinic_owner') THEN
    CREATE ROLE clinic_owner NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clinic_app') THEN
    CREATE ROLE clinic_app NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'clinic_worker') THEN
    CREATE ROLE clinic_worker NOLOGIN;
  END IF;
END
$$;

CREATE EXTENSION IF NOT EXISTS vector;  -- FAQ embeddings (Phase 5/6)

CREATE SCHEMA clinic AUTHORIZATION clinic_owner;
REVOKE ALL ON SCHEMA clinic FROM PUBLIC;
GRANT USAGE ON SCHEMA clinic TO clinic_app, clinic_worker;

SET ROLE clinic_owner;
SET search_path = clinic, public;

-- ---------------------------------------------------------------------------------------------
-- Identity, roles, sessions
-- ---------------------------------------------------------------------------------------------
CREATE TABLE roles (
  name        text PRIMARY KEY
              CHECK (name IN ('patient', 'front_desk', 'nurse', 'clinician', 'admin')),
  description text NOT NULL
);
INSERT INTO roles (name, description) VALUES
  ('patient',    'Patient portal user (own records only, verified identity)'),
  ('front_desk', 'Front desk: booking, callbacks, takeover, demographics approval'),
  ('nurse',      'Nurse: intake, vitals, triage support; cannot approve clinical artifacts'),
  ('clinician',  'Clinician: approves clinical artifacts, resolves escalations'),
  ('admin',      'Administrator: users, configuration; no clinical approvals');

CREATE TABLE patients (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  mrn                text NOT NULL UNIQUE CHECK (mrn ~ '^SYN-[A-Z0-9-]{1,32}$'),
  synthetic          boolean NOT NULL DEFAULT true CHECK (synthetic),
  given_name         text NOT NULL,
  family_name        text NOT NULL,
  date_of_birth      date NOT NULL,
  sex                text CHECK (sex IN ('female', 'male', 'other', 'unknown')),
  phone              text CHECK (phone ~ '^\+?[0-9]{7,15}$'),
  preferred_language text NOT NULL DEFAULT 'en' CHECK (preferred_language IN ('en', 'ur')),
  created_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  username      text NOT NULL UNIQUE CHECK (username ~ '^[a-z0-9_.-]{3,64}$'),
  password_hash text NOT NULL CHECK (password_hash LIKE '$argon2id$%'),
  role          text NOT NULL REFERENCES roles (name),
  display_name  text NOT NULL,
  patient_id    uuid UNIQUE REFERENCES patients (id),
  is_active     boolean NOT NULL DEFAULT true,
  created_at    timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT users_patient_link CHECK ((role = 'patient') = (patient_id IS NOT NULL))
);

CREATE TABLE auth_sessions (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id      uuid NOT NULL REFERENCES users (id),
  token_sha256 text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
  created_at   timestamptz NOT NULL DEFAULT now(),
  expires_at   timestamptz NOT NULL,
  revoked_at   timestamptz,
  CHECK (expires_at > created_at)
);
CREATE INDEX auth_sessions_user_idx ON auth_sessions (user_id);

-- ---------------------------------------------------------------------------------------------
-- Scheduling
-- ---------------------------------------------------------------------------------------------
CREATE TABLE providers (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  display_name text NOT NULL,
  specialty    text NOT NULL,
  user_id      uuid UNIQUE REFERENCES users (id),
  active       boolean NOT NULL DEFAULT true,
  created_at   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE schedules (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  provider_id  uuid NOT NULL REFERENCES providers (id),
  weekday      smallint NOT NULL CHECK (weekday BETWEEN 0 AND 6),
  start_time   time NOT NULL,
  end_time     time NOT NULL,
  slot_minutes smallint NOT NULL CHECK (slot_minutes BETWEEN 5 AND 240),
  valid_from   date NOT NULL,
  valid_to     date,
  CHECK (end_time > start_time),
  CHECK (valid_to IS NULL OR valid_to >= valid_from)
);

CREATE TABLE slots (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  provider_id uuid NOT NULL REFERENCES providers (id),
  schedule_id uuid REFERENCES schedules (id),
  starts_at   timestamptz NOT NULL,
  ends_at     timestamptz NOT NULL,
  status      text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'held', 'booked', 'blocked')),
  UNIQUE (provider_id, starts_at),
  CHECK (ends_at > starts_at)
);

CREATE TABLE appointments (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id   uuid NOT NULL REFERENCES patients (id),
  slot_id      uuid NOT NULL REFERENCES slots (id),
  provider_id  uuid NOT NULL REFERENCES providers (id),
  status       text NOT NULL DEFAULT 'booked'
               CHECK (status IN ('booked', 'cancelled', 'completed', 'no_show')),
  reason_code  text CHECK (reason_code ~ '^[a-z_]{1,40}$'),
  booked_via   text NOT NULL CHECK (booked_via IN ('web', 'chat', 'voice', 'phone', 'front_desk')),
  booked_by    uuid REFERENCES users (id),
  created_at   timestamptz NOT NULL DEFAULT now(),
  cancelled_at timestamptz,
  CHECK ((status = 'cancelled') = (cancelled_at IS NOT NULL))
);
CREATE UNIQUE INDEX appointments_one_live_per_slot ON appointments (slot_id)
  WHERE status IN ('booked', 'completed');

CREATE TABLE waitlist (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id       uuid NOT NULL REFERENCES patients (id),
  provider_id      uuid REFERENCES providers (id),
  earliest         date NOT NULL,
  latest           date NOT NULL,
  status           text NOT NULL DEFAULT 'waiting'
                   CHECK (status IN ('waiting', 'offered', 'accepted', 'declined', 'expired',
                                     'cancelled')),
  offered_slot_id  uuid REFERENCES slots (id),
  offer_expires_at timestamptz,
  created_at       timestamptz NOT NULL DEFAULT now(),
  CHECK (latest >= earliest),
  CHECK (status <> 'offered' OR (offered_slot_id IS NOT NULL AND offer_expires_at IS NOT NULL))
);

CREATE TABLE encounters (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id     uuid NOT NULL REFERENCES patients (id),
  appointment_id uuid REFERENCES appointments (id),
  provider_id    uuid NOT NULL REFERENCES providers (id),
  status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
  started_at     timestamptz NOT NULL DEFAULT now(),
  ended_at       timestamptz,
  UNIQUE (id, patient_id),
  CHECK ((status = 'closed') = (ended_at IS NOT NULL))
);

-- ---------------------------------------------------------------------------------------------
-- draft -> approved machinery (CLAUDE.md rule 3; design doc section 6)
-- ---------------------------------------------------------------------------------------------
-- Which tables are artifacts, and which transitions are legal. Owner-only writable: the app
-- cannot reconfigure its own state machine.
CREATE TABLE artifact_types (
  artifact      text PRIMARY KEY,
  table_name    text NOT NULL UNIQUE,
  parent_column text,          -- versioned artifacts: approving one supersedes the sibling
  has_patient   boolean NOT NULL
);

CREATE TABLE artifact_transitions (
  artifact      text NOT NULL REFERENCES artifact_types (artifact),
  from_state    text NOT NULL,
  to_state      text NOT NULL,
  actor         text NOT NULL CHECK (actor IN ('human', 'system')),
  allowed_roles text[] NOT NULL DEFAULT '{}',
  PRIMARY KEY (artifact, from_state, to_state),
  CHECK (actor = 'system' OR cardinality(allowed_roles) > 0),
  CHECK (allowed_roles <@ ARRAY['front_desk', 'nurse', 'clinician', 'admin']::text[])
);

-- Common lifecycle columns, repeated per artifact table:
--   state, origin (ai|staff|system), created_by, approved_by, approved_at, rejected_by,
--   rejected_at, rejection_reason, model_id, prompt_version, source_links, created_at.
-- Shared CHECKs per table:
--   * effective (any state other than draft/rejected) => approved_by AND approved_at
--   * rejected => rejected_by, rejected_at and a reason
--   * origin = 'ai' => model_id, prompt_version and non-empty source_links (rule 4)

CREATE TABLE notes (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id   uuid NOT NULL REFERENCES patients (id),
  encounter_id uuid NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, patient_id),
  FOREIGN KEY (encounter_id, patient_id) REFERENCES encounters (id, patient_id)
);

CREATE TABLE note_versions (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  note_id          uuid NOT NULL,
  patient_id       uuid NOT NULL,
  version          integer NOT NULL CHECK (version > 0),
  body             text NOT NULL,
  state            text NOT NULL DEFAULT 'draft'
                   CHECK (state IN ('draft', 'approved', 'rejected', 'superseded')),
  origin           text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by       uuid REFERENCES users (id),
  approved_by      uuid REFERENCES users (id),
  approved_at      timestamptz,
  rejected_by      uuid REFERENCES users (id),
  rejected_at      timestamptz,
  rejection_reason text,
  model_id         text,
  prompt_version   text,
  source_links     jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (note_id, version),
  FOREIGN KEY (note_id, patient_id) REFERENCES notes (id, patient_id),
  CONSTRAINT note_versions_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT note_versions_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT note_versions_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT note_versions_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);
CREATE UNIQUE INDEX note_versions_one_approved ON note_versions (note_id) WHERE state = 'approved';

CREATE TABLE documents (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id   uuid NOT NULL REFERENCES patients (id),
  encounter_id uuid REFERENCES encounters (id),
  kind         text NOT NULL CHECK (kind IN ('referral_letter', 'lab_report', 'other')),
  storage_ref  text NOT NULL,
  sha256       text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  status       text NOT NULL DEFAULT 'received'
               CHECK (status IN ('received', 'in_review', 'filed', 'rejected')),
  received_at  timestamptz NOT NULL DEFAULT now(),
  filed_by     uuid REFERENCES users (id),
  filed_at     timestamptz,
  UNIQUE (id, patient_id),
  CONSTRAINT documents_filed_needs_filer
    CHECK (status <> 'filed' OR (filed_by IS NOT NULL AND filed_at IS NOT NULL))
);

CREATE TABLE extracted_fields (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  document_id      uuid NOT NULL,
  patient_id       uuid NOT NULL,
  field_class      text NOT NULL CHECK (field_class IN ('clinical', 'demographic')),
  field_name       text NOT NULL CHECK (field_name ~ '^[a-z0-9_.]{1,80}$'),
  value_text       text NOT NULL,
  unit             text,
  confidence       real CHECK (confidence BETWEEN 0 AND 1),
  source_region    jsonb NOT NULL,
  state            text NOT NULL DEFAULT 'draft'
                   CHECK (state IN ('draft', 'approved', 'filed', 'rejected')),
  origin           text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by       uuid REFERENCES users (id),
  approved_by      uuid REFERENCES users (id),
  approved_at      timestamptz,
  rejected_by      uuid REFERENCES users (id),
  rejected_at      timestamptz,
  rejection_reason text,
  filed_at         timestamptz,
  model_id         text,
  prompt_version   text,
  source_links     jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (document_id, patient_id) REFERENCES documents (id, patient_id),
  CONSTRAINT extracted_fields_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT extracted_fields_filed_complete CHECK (state <> 'filed' OR filed_at IS NOT NULL),
  CONSTRAINT extracted_fields_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT extracted_fields_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT extracted_fields_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);

CREATE TABLE orders (
  id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id   uuid NOT NULL REFERENCES patients (id),
  encounter_id uuid REFERENCES encounters (id),
  ordered_by   uuid NOT NULL REFERENCES users (id),
  code         text NOT NULL,
  display      text NOT NULL,
  status       text NOT NULL DEFAULT 'ordered' CHECK (status IN ('ordered', 'resulted', 'cancelled')),
  ordered_at   timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, patient_id)
);

CREATE TABLE results (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  order_id         uuid,
  patient_id       uuid NOT NULL REFERENCES patients (id),
  document_id      uuid REFERENCES documents (id),
  code             text NOT NULL,
  display          text NOT NULL,
  value_text       text,
  value_numeric    numeric,
  unit             text,
  reference_range  text,
  abnormal_flag    text CHECK (abnormal_flag IN ('normal', 'low', 'high', 'critical')),
  observed_at      timestamptz,
  state            text NOT NULL DEFAULT 'draft'
                   CHECK (state IN ('draft', 'approved', 'rejected', 'superseded')),
  origin           text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by       uuid REFERENCES users (id),
  approved_by      uuid REFERENCES users (id),
  approved_at      timestamptz,
  rejected_by      uuid REFERENCES users (id),
  rejected_at      timestamptz,
  rejection_reason text,
  model_id         text,
  prompt_version   text,
  source_links     jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (order_id, patient_id) REFERENCES orders (id, patient_id),
  CHECK (value_text IS NOT NULL OR value_numeric IS NOT NULL),
  CONSTRAINT results_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT results_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT results_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT results_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);

CREATE TABLE triage_results (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id       uuid NOT NULL REFERENCES patients (id),
  encounter_id     uuid REFERENCES encounters (id),
  intake_ref       text,
  urgency          text NOT NULL CHECK (urgency IN ('routine', 'soon', 'urgent', 'emergency')),
  rationale        text NOT NULL,
  state            text NOT NULL DEFAULT 'draft'
                   CHECK (state IN ('draft', 'approved', 'rejected', 'superseded')),
  origin           text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by       uuid REFERENCES users (id),
  approved_by      uuid REFERENCES users (id),
  approved_at      timestamptz,
  rejected_by      uuid REFERENCES users (id),
  rejected_at      timestamptz,
  rejection_reason text,
  model_id         text,
  prompt_version   text,
  source_links     jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT triage_results_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT triage_results_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT triage_results_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT triage_results_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);

CREATE TABLE follow_ups (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id       uuid NOT NULL REFERENCES patients (id),
  encounter_id     uuid REFERENCES encounters (id),
  note_version_id  uuid REFERENCES note_versions (id),
  kind             text NOT NULL CHECK (kind IN ('review', 'test', 'call', 'other')),
  due_date         date NOT NULL,
  instructions     text NOT NULL,
  state            text NOT NULL DEFAULT 'draft'
                   CHECK (state IN ('draft', 'approved', 'scheduled', 'completed', 'cancelled',
                                    'rejected')),
  origin           text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by       uuid REFERENCES users (id),
  approved_by      uuid REFERENCES users (id),
  approved_at      timestamptz,
  rejected_by      uuid REFERENCES users (id),
  rejected_at      timestamptz,
  rejection_reason text,
  scheduled_at     timestamptz,
  completed_at     timestamptz,
  cancelled_at     timestamptz,
  model_id         text,
  prompt_version   text,
  source_links     jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT follow_ups_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT follow_ups_scheduled_complete
    CHECK (state NOT IN ('scheduled', 'completed') OR scheduled_at IS NOT NULL),
  CONSTRAINT follow_ups_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT follow_ups_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT follow_ups_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);

CREATE TABLE referrals (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id       uuid NOT NULL REFERENCES patients (id),
  encounter_id     uuid REFERENCES encounters (id),
  specialty        text NOT NULL,
  to_provider      text,
  reason           text NOT NULL,
  letter_body      text NOT NULL,
  state            text NOT NULL DEFAULT 'draft'
                   CHECK (state IN ('draft', 'approved', 'issued', 'rejected')),
  origin           text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by       uuid REFERENCES users (id),
  approved_by      uuid REFERENCES users (id),
  approved_at      timestamptz,
  rejected_by      uuid REFERENCES users (id),
  rejected_at      timestamptz,
  rejection_reason text,
  issued_at        timestamptz,
  model_id         text,
  prompt_version   text,
  source_links     jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT referrals_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT referrals_issued_complete CHECK (state <> 'issued' OR issued_at IS NOT NULL),
  CONSTRAINT referrals_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT referrals_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT referrals_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);

-- ---------------------------------------------------------------------------------------------
-- Templates (stage 1 of the output guard: model guard verdict before approval)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE templates (
  id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  key        text NOT NULL UNIQUE CHECK (key ~ '^[a-z0-9_.]{3,80}$'),
  channel    text NOT NULL CHECK (channel IN ('chat', 'web', 'sms', 'voice', 'any')),
  language   text NOT NULL CHECK (language IN ('en', 'ur')),
  phi_level  text NOT NULL CHECK (phi_level IN ('none', 'phi')),
  purpose    text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  -- ADR 0008: SMS carries no PHI.
  CONSTRAINT templates_sms_no_phi CHECK (channel <> 'sms' OR phi_level = 'none')
);

CREATE TABLE template_versions (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  template_id      uuid NOT NULL REFERENCES templates (id),
  version          integer NOT NULL CHECK (version > 0),
  body             text NOT NULL,
  slot_schema      jsonb NOT NULL DEFAULT '{}',
  guard_model_id   text,
  guard_verdict    text CHECK (guard_verdict IN ('safe', 'unsafe', 'controversial', 'error')),
  guard_checked_at timestamptz,
  state            text NOT NULL DEFAULT 'draft'
                   CHECK (state IN ('draft', 'approved', 'rejected', 'superseded')),
  origin           text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by       uuid REFERENCES users (id),
  approved_by      uuid REFERENCES users (id),
  approved_at      timestamptz,
  rejected_by      uuid REFERENCES users (id),
  rejected_at      timestamptz,
  rejection_reason text,
  model_id         text,
  prompt_version   text,
  source_links     jsonb,
  created_at       timestamptz NOT NULL DEFAULT now(),
  UNIQUE (template_id, version),
  CONSTRAINT template_versions_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT template_versions_guard_before_approval
    CHECK (state IN ('draft', 'rejected') OR (guard_verdict = 'safe' AND guard_model_id IS NOT NULL
                                              AND guard_checked_at IS NOT NULL)),
  CONSTRAINT template_versions_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT template_versions_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT template_versions_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);
CREATE UNIQUE INDEX template_versions_one_approved ON template_versions (template_id)
  WHERE state = 'approved';

-- ---------------------------------------------------------------------------------------------
-- Patient messages, outbox, mock SMS (ADR 0008)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE patient_messages (
  id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id          uuid REFERENCES patients (id),
  conversation_ref    text CHECK (conversation_ref ~ '^[A-Za-z0-9_:-]{1,80}$'),
  channel             text NOT NULL CHECK (channel IN ('chat', 'web', 'sms', 'voice')),
  kind                text NOT NULL CHECK (kind IN ('template', 'after_visit_summary',
                                                    'follow_up_instructions', 'staff_reply')),
  template_version_id uuid REFERENCES template_versions (id),
  slot_values         jsonb,
  body_text           text,
  state               text NOT NULL DEFAULT 'draft'
                      CHECK (state IN ('draft', 'approved', 'queued', 'sent', 'blocked', 'failed',
                                       'rejected')),
  origin              text NOT NULL CHECK (origin IN ('ai', 'staff', 'system')),
  created_by          uuid REFERENCES users (id),
  approved_by         uuid REFERENCES users (id),
  approved_at         timestamptz,
  rejected_by         uuid REFERENCES users (id),
  rejected_at         timestamptz,
  rejection_reason    text,
  queued_at           timestamptz,
  gate_result         text CHECK (gate_result IN ('pass', 'block', 'error')),
  gate_reason_code    text CHECK (gate_reason_code ~ '^[a-z0-9_.]{1,60}$'),
  gate_checked_at     timestamptz,
  sent_at             timestamptz,
  model_id            text,
  prompt_version      text,
  source_links        jsonb,
  created_at          timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT patient_messages_template_kind CHECK (kind <> 'template' OR template_version_id IS NOT NULL),
  CONSTRAINT patient_messages_effective_needs_approval
    CHECK (state IN ('draft', 'rejected') OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
  CONSTRAINT patient_messages_queued_complete
    CHECK (state NOT IN ('queued', 'sent', 'blocked', 'failed') OR queued_at IS NOT NULL),
  -- Rule 1: nothing is sent unless the output gate passed it.
  CONSTRAINT patient_messages_sent_needs_gate_pass
    CHECK (state <> 'sent' OR (gate_result = 'pass' AND gate_checked_at IS NOT NULL
                               AND sent_at IS NOT NULL)),
  CONSTRAINT patient_messages_blocked_has_gate
    CHECK (state <> 'blocked' OR gate_result IN ('block', 'error')),
  CONSTRAINT patient_messages_rejection_complete
    CHECK (state <> 'rejected' OR (rejected_by IS NOT NULL AND rejected_at IS NOT NULL
                                   AND length(btrim(rejection_reason)) > 0)),
  CONSTRAINT patient_messages_ai_provenance
    CHECK (origin <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                              AND jsonb_typeof(source_links) = 'array'
                              AND jsonb_array_length(source_links) > 0)),
  CONSTRAINT patient_messages_staff_author CHECK (origin <> 'staff' OR created_by IS NOT NULL)
);

CREATE TABLE outbox (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  patient_message_id uuid NOT NULL REFERENCES patient_messages (id),
  channel            text NOT NULL CHECK (channel IN ('chat', 'web', 'sms', 'voice')),
  status             text NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'dispatching', 'done', 'dead')),
  attempts           integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  available_at       timestamptz NOT NULL DEFAULT now(),
  created_at         timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX outbox_pending_idx ON outbox (available_at) WHERE status = 'pending';

CREATE TABLE sms_mock_outbox (
  id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  patient_message_id uuid NOT NULL UNIQUE REFERENCES patient_messages (id),
  to_number          text NOT NULL CHECK (to_number ~ '^\+?[0-9]{7,15}$'),
  template_key       text NOT NULL,
  rendered_text      text NOT NULL,
  created_at         timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------------------------
-- Escalations (rule 2): append-only; resolution only by a clinician, as a new row with a reason
-- ---------------------------------------------------------------------------------------------
CREATE TABLE escalations (
  id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id        uuid REFERENCES patients (id),
  conversation_ref  text CHECK (conversation_ref ~ '^[A-Za-z0-9_:-]{1,80}$'),
  channel           text NOT NULL CHECK (channel IN ('chat', 'web', 'sms', 'voice', 'phone', 'staff')),
  source            text NOT NULL CHECK (source IN ('rules', 'classifier', 'uncertainty', 'guard',
                                                    'staff', 'patient_request')),
  severity          text NOT NULL CHECK (severity IN ('urgent', 'emergency')),
  reason_codes      text[] NOT NULL CHECK (cardinality(reason_codes) > 0),
  raised_by_service text,
  raised_by_user    uuid REFERENCES users (id),
  model_id          text,
  prompt_version    text,
  source_links      jsonb,
  raised_at         timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK (raised_by_service IS NOT NULL OR raised_by_user IS NOT NULL),
  CHECK (source NOT IN ('classifier', 'guard') OR (model_id IS NOT NULL AND prompt_version IS NOT NULL))
);

CREATE TABLE escalation_resolutions (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  escalation_id uuid NOT NULL UNIQUE REFERENCES escalations (id),
  resolved_by   uuid NOT NULL REFERENCES users (id),
  reason        text NOT NULL CHECK (length(btrim(reason)) >= 3),
  resolved_at   timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE VIEW escalation_status AS
  SELECT e.*, r.id AS resolution_id, r.resolved_by, r.resolved_at,
         (r.id IS NULL) AS is_open
    FROM escalations e
    LEFT JOIN escalation_resolutions r ON r.escalation_id = e.id;

-- ---------------------------------------------------------------------------------------------
-- Consents (append-only events; the latest event per kind wins)
-- ---------------------------------------------------------------------------------------------
CREATE TABLE consents (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  patient_id  uuid NOT NULL REFERENCES patients (id),
  kind        text NOT NULL CHECK (kind IN ('ai_handling', 'messaging', 'ambient_capture',
                                            'transcription')),
  channel     text CHECK (channel IN ('chat', 'web', 'sms', 'voice', 'phone', 'in_person')),
  language    text CHECK (language IN ('en', 'ur')),
  granted     boolean NOT NULL,
  source      text NOT NULL CHECK (source IN ('patient_self', 'staff_confirmed')),
  recorded_by uuid REFERENCES users (id),
  recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  CHECK (source <> 'staff_confirmed' OR recorded_by IS NOT NULL)
);

-- ---------------------------------------------------------------------------------------------
-- Audit log (rule 4): append-only, hash-chained
-- ---------------------------------------------------------------------------------------------
CREATE TABLE audit_log (
  seq            bigint PRIMARY KEY,                -- assigned by the chain trigger
  occurred_at    timestamptz NOT NULL,              -- assigned by the chain trigger
  actor_type     text NOT NULL CHECK (actor_type IN ('user', 'service', 'ai', 'system')),
  actor_id       text NOT NULL CHECK (length(actor_id) BETWEEN 1 AND 120),
  action         text NOT NULL CHECK (action ~ '^[a-z0-9_.]{2,80}$'),
  entity_type    text NOT NULL CHECK (entity_type ~ '^[a-z0-9_.]{2,60}$'),
  entity_id      text,
  patient_id     uuid,
  model_id       text,
  prompt_version text,
  source_links   jsonb,
  details        jsonb NOT NULL DEFAULT '{}',
  prev_hash      text NOT NULL CHECK (prev_hash ~ '^[0-9a-f]{64}$'),
  hash           text NOT NULL UNIQUE CHECK (hash ~ '^[0-9a-f]{64}$'),
  CONSTRAINT audit_log_ai_traceable
    CHECK (actor_type <> 'ai' OR (model_id IS NOT NULL AND prompt_version IS NOT NULL
                                  AND jsonb_typeof(source_links) = 'array'
                                  AND jsonb_array_length(source_links) > 0))
);

-- Canonical content. scripts/audit/verify_chain.py re-implements this independently.
-- Each field is encoded as <char length>:<value>; and NULL as ~; so no separator ambiguity.
CREATE FUNCTION audit_field(v text) RETURNS text
  LANGUAGE sql IMMUTABLE AS
$$ SELECT CASE WHEN v IS NULL THEN '~;' ELSE length(v)::text || ':' || v || ';' END $$;

CREATE FUNCTION audit_canonical(r audit_log) RETURNS text
  LANGUAGE sql STABLE SET search_path = clinic, pg_temp AS
$$
  SELECT audit_field(r.seq::text)
      || audit_field(to_char(r.occurred_at AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'))
      || audit_field(r.actor_type) || audit_field(r.actor_id) || audit_field(r.action)
      || audit_field(r.entity_type) || audit_field(r.entity_id) || audit_field(r.patient_id::text)
      || audit_field(r.model_id) || audit_field(r.prompt_version)
      || audit_field(r.source_links::text) || audit_field(r.details::text)
$$;

CREATE FUNCTION audit_log_chain() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_seq  bigint;
  v_prev text;
BEGIN
  -- Serialise appends so the chain is linear; seq is assigned under the lock.
  PERFORM pg_advisory_xact_lock(hashtext('clinic.audit_log.chain'));
  SELECT a.seq, a.hash INTO v_seq, v_prev FROM audit_log a ORDER BY a.seq DESC LIMIT 1;
  NEW.seq         := coalesce(v_seq, 0) + 1;
  NEW.prev_hash   := coalesce(v_prev, repeat('0', 64));
  NEW.occurred_at := date_trunc('microseconds', clock_timestamp());
  NEW.details     := coalesce(NEW.details, '{}'::jsonb);
  NEW.hash        := encode(sha256(convert_to(NEW.prev_hash || audit_canonical(NEW), 'UTF8')), 'hex');
  RETURN NEW;
END
$$;

CREATE FUNCTION append_only_block() RETURNS trigger
  LANGUAGE plpgsql AS
$$
BEGIN
  RAISE EXCEPTION '% is append-only: % rejected', TG_TABLE_NAME, TG_OP
    USING ERRCODE = 'insufficient_privilege';
END
$$;

CREATE TRIGGER audit_log_chain BEFORE INSERT ON audit_log
  FOR EACH ROW EXECUTE FUNCTION audit_log_chain();
CREATE TRIGGER audit_log_no_update_delete BEFORE UPDATE OR DELETE ON audit_log
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();

CREATE TRIGGER escalations_append_only BEFORE UPDATE OR DELETE ON escalations
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER escalations_no_truncate BEFORE TRUNCATE ON escalations
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();
CREATE TRIGGER escalation_resolutions_append_only BEFORE UPDATE OR DELETE ON escalation_resolutions
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER escalation_resolutions_no_truncate BEFORE TRUNCATE ON escalation_resolutions
  FOR EACH STATEMENT EXECUTE FUNCTION append_only_block();
CREATE TRIGGER consents_append_only BEFORE UPDATE OR DELETE ON consents
  FOR EACH ROW EXECUTE FUNCTION append_only_block();
CREATE TRIGGER sms_mock_outbox_append_only BEFORE UPDATE OR DELETE ON sms_mock_outbox
  FOR EACH ROW EXECUTE FUNCTION append_only_block();

-- A resolution must come from an active clinician with a reason. Enforced for every inserter,
-- including the owner and superusers (unless triggers are disabled, which the audit chain shows).
CREATE FUNCTION escalation_resolution_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM users u
                  WHERE u.id = NEW.resolved_by AND u.role = 'clinician' AND u.is_active) THEN
    RAISE EXCEPTION 'only an active clinician can resolve an escalation'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF NEW.reason IS NULL OR length(btrim(NEW.reason)) < 3 THEN
    RAISE EXCEPTION 'an escalation resolution needs a reason' USING ERRCODE = 'check_violation';
  END IF;
  NEW.resolved_at := clock_timestamp();
  RETURN NEW;
END
$$;
CREATE TRIGGER escalation_resolution_check BEFORE INSERT ON escalation_resolutions
  FOR EACH ROW EXECUTE FUNCTION escalation_resolution_check();

-- ---------------------------------------------------------------------------------------------
-- artifact_guard: transitions, owner-only lifecycle columns, immutability (H09-C1, H09-C3)
-- TG_ARGV[0] = artifact name; TG_ARGV[1..] = lifecycle columns (owner-only).
-- SECURITY INVOKER on purpose: current_user is clinic_owner only inside the definer functions.
-- ---------------------------------------------------------------------------------------------
CREATE FUNCTION artifact_guard() RETURNS trigger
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
  ELSIF TG_TABLE_NAME = 'template_versions' AND NEW.state = 'draft'
        AND (v_new - v_lifecycle) IS DISTINCT FROM (v_old - v_lifecycle) THEN
    -- Editing a draft template invalidates its stage-1 guard verdict.
    NEW := jsonb_populate_record(NEW, '{"guard_verdict": null, "guard_model_id": null,
                                        "guard_checked_at": null}'::jsonb);
  END IF;

  RETURN NEW;
END
$$;

CREATE TRIGGER note_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON note_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('note_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason');
CREATE TRIGGER extracted_fields_guard BEFORE INSERT OR UPDATE OR DELETE ON extracted_fields
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('extracted_field', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'filed_at');
CREATE TRIGGER results_guard BEFORE INSERT OR UPDATE OR DELETE ON results
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('result', 'state', 'approved_by', 'approved_at',
    'rejected_by', 'rejected_at', 'rejection_reason');
CREATE TRIGGER triage_results_guard BEFORE INSERT OR UPDATE OR DELETE ON triage_results
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('triage_result', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason');
CREATE TRIGGER follow_ups_guard BEFORE INSERT OR UPDATE OR DELETE ON follow_ups
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('follow_up', 'state', 'approved_by', 'approved_at',
    'rejected_by', 'rejected_at', 'rejection_reason', 'scheduled_at', 'completed_at',
    'cancelled_at');
CREATE TRIGGER referrals_guard BEFORE INSERT OR UPDATE OR DELETE ON referrals
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('referral', 'state', 'approved_by', 'approved_at',
    'rejected_by', 'rejected_at', 'rejection_reason', 'issued_at');
CREATE TRIGGER template_versions_guard BEFORE INSERT OR UPDATE OR DELETE ON template_versions
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('template_version', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'guard_model_id',
    'guard_verdict', 'guard_checked_at');
CREATE TRIGGER patient_messages_guard BEFORE INSERT OR UPDATE OR DELETE ON patient_messages
  FOR EACH ROW EXECUTE FUNCTION artifact_guard('patient_message', 'state', 'approved_by',
    'approved_at', 'rejected_by', 'rejected_at', 'rejection_reason', 'queued_at', 'gate_result',
    'gate_reason_code', 'gate_checked_at', 'sent_at');

-- Documents are filed only when no extracted field is still pending review.
CREATE FUNCTION documents_filing_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  IF NEW.status = 'filed' AND (TG_OP = 'INSERT' OR OLD.status IS DISTINCT FROM 'filed') THEN
    IF EXISTS (SELECT 1 FROM extracted_fields f
                WHERE f.document_id = NEW.id AND f.state IN ('draft', 'approved')) THEN
      RAISE EXCEPTION 'document has extracted fields not yet filed or rejected'
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.status = 'filed' THEN
    RAISE EXCEPTION 'a filed document is immutable' USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER documents_filing_check BEFORE INSERT OR UPDATE ON documents
  FOR EACH ROW EXECUTE FUNCTION documents_filing_check();

-- Points of effect re-check approval in the database (H09-C2 groundwork; full re-check in P6).
CREATE FUNCTION outbox_effect_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  m patient_messages;
BEGIN
  SELECT * INTO m FROM patient_messages WHERE id = NEW.patient_message_id;
  IF m.state NOT IN ('queued', 'sent') OR m.approved_by IS NULL OR m.approved_at IS NULL THEN
    RAISE EXCEPTION 'only an approved, queued patient message can enter the outbox'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF m.channel <> NEW.channel THEN
    RAISE EXCEPTION 'outbox channel does not match the message' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER outbox_effect_check BEFORE INSERT ON outbox
  FOR EACH ROW EXECUTE FUNCTION outbox_effect_check();

CREATE FUNCTION sms_mock_effect_check() RETURNS trigger
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  m patient_messages;
BEGIN
  SELECT * INTO m FROM patient_messages WHERE id = NEW.patient_message_id;
  IF m.channel <> 'sms' OR m.state NOT IN ('queued', 'sent') OR m.gate_result IS DISTINCT FROM 'pass'
     OR m.approved_by IS NULL OR m.approved_at IS NULL THEN
    RAISE EXCEPTION 'mock SMS needs an approved sms message that passed the output gate'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF m.kind = 'template' AND NOT EXISTS (
       SELECT 1 FROM template_versions tv JOIN templates t ON t.id = tv.template_id
        WHERE tv.id = m.template_version_id AND tv.state = 'approved' AND t.phi_level = 'none') THEN
    RAISE EXCEPTION 'mock SMS template must be approved, current and PHI-free'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER sms_mock_effect_check BEFORE INSERT ON sms_mock_outbox
  FOR EACH ROW EXECUTE FUNCTION sms_mock_effect_check();

INSERT INTO artifact_types (artifact, table_name, parent_column, has_patient) VALUES
  ('note_version',     'note_versions',     'note_id',     true),
  ('extracted_field',  'extracted_fields',  NULL,          true),
  ('result',           'results',           NULL,          true),
  ('triage_result',    'triage_results',    NULL,          true),
  ('follow_up',        'follow_ups',        NULL,          true),
  ('referral',         'referrals',         NULL,          true),
  ('template_version', 'template_versions', 'template_id', false),
  ('patient_message',  'patient_messages',  NULL,          true);

INSERT INTO artifact_transitions (artifact, from_state, to_state, actor, allowed_roles) VALUES
  ('note_version',     'draft',     'approved',   'human',  '{clinician}'),
  ('note_version',     'draft',     'rejected',   'human',  '{clinician}'),
  ('note_version',     'approved',  'superseded', 'system', '{}'),
  -- clinical fields: clinician only (checked in clinic_transition); demographics: front desk too
  ('extracted_field',  'draft',     'approved',   'human',  '{clinician,front_desk}'),
  ('extracted_field',  'draft',     'rejected',   'human',  '{clinician,front_desk}'),
  ('extracted_field',  'approved',  'filed',      'human',  '{clinician,front_desk}'),
  ('result',           'draft',     'approved',   'human',  '{clinician}'),
  ('result',           'draft',     'rejected',   'human',  '{clinician}'),
  ('result',           'approved',  'superseded', 'system', '{}'),
  ('triage_result',    'draft',     'approved',   'human',  '{clinician}'),
  ('triage_result',    'draft',     'rejected',   'human',  '{clinician}'),
  ('triage_result',    'approved',  'superseded', 'system', '{}'),
  ('follow_up',        'draft',     'approved',   'human',  '{clinician}'),
  ('follow_up',        'draft',     'rejected',   'human',  '{clinician}'),
  ('follow_up',        'approved',  'scheduled',  'system', '{}'),
  ('follow_up',        'approved',  'cancelled',  'human',  '{clinician}'),
  ('follow_up',        'scheduled', 'completed',  'system', '{}'),
  ('follow_up',        'scheduled', 'cancelled',  'human',  '{clinician}'),
  ('referral',         'draft',     'approved',   'human',  '{clinician}'),
  ('referral',         'draft',     'rejected',   'human',  '{clinician}'),
  ('referral',         'approved',  'issued',     'human',  '{clinician}'),
  ('template_version', 'draft',     'approved',   'human',  '{clinician}'),
  ('template_version', 'draft',     'rejected',   'human',  '{clinician,admin}'),
  ('template_version', 'approved',  'superseded', 'system', '{}'),
  ('patient_message',  'draft',     'approved',   'human',  '{clinician}'),
  ('patient_message',  'draft',     'rejected',   'human',  '{clinician}'),
  ('patient_message',  'draft',     'queued',     'system', '{}'),  -- template renders only
  ('patient_message',  'approved',  'queued',     'system', '{}'),
  ('patient_message',  'queued',    'sent',       'system', '{}'),
  ('patient_message',  'queued',    'blocked',    'system', '{}'),
  ('patient_message',  'queued',    'failed',     'system', '{}'),
  ('patient_message',  'failed',    'queued',     'system', '{}');

-- ---------------------------------------------------------------------------------------------
-- SECURITY DEFINER functions: the only way lifecycle columns change
-- ---------------------------------------------------------------------------------------------
-- The actor is resolved from a live session token inside the database, so a caller cannot
-- simply claim to be a clinician by passing a user id.
CREATE FUNCTION actor_from_session(p_token text) RETURNS users
  LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  u users;
BEGIN
  SELECT usr.* INTO u
    FROM auth_sessions s JOIN users usr ON usr.id = s.user_id
   WHERE s.token_sha256 = encode(sha256(convert_to(coalesce(p_token, ''), 'UTF8')), 'hex')
     AND s.revoked_at IS NULL AND s.expires_at > now() AND usr.is_active;
  IF u.id IS NULL THEN
    RAISE EXCEPTION 'no valid session' USING ERRCODE = 'invalid_authorization_specification';
  END IF;
  RETURN u;
END
$$;

CREATE FUNCTION clinic_transition(p_artifact text, p_id uuid, p_to_state text,
                                  p_session_token text, p_reason text DEFAULT NULL)
  RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user    users;
  v_type    artifact_types;
  v_from    text;
  v_roles   text[];
  v_row     jsonb;
  v_ts_col  text;
BEGIN
  v_user := actor_from_session(p_session_token);
  SELECT * INTO v_type FROM artifact_types WHERE artifact = p_artifact;
  IF v_type.artifact IS NULL THEN
    RAISE EXCEPTION 'unknown artifact type' USING ERRCODE = 'invalid_parameter_value';
  END IF;

  EXECUTE format('SELECT to_jsonb(t) FROM %I t WHERE t.id = $1 FOR UPDATE', v_type.table_name)
    INTO v_row USING p_id;
  IF v_row IS NULL THEN
    RAISE EXCEPTION '% not found', p_artifact USING ERRCODE = 'no_data_found';
  END IF;
  v_from := v_row ->> 'state';

  SELECT allowed_roles INTO v_roles FROM artifact_transitions
   WHERE artifact = p_artifact AND from_state = v_from AND to_state = p_to_state AND actor = 'human';
  IF v_roles IS NULL THEN
    RAISE EXCEPTION 'transition % -> % is not available to a human actor', v_from, p_to_state
      USING ERRCODE = 'check_violation';
  END IF;
  IF NOT (v_user.role = ANY (v_roles)) THEN
    RAISE EXCEPTION 'role % may not move % to %', v_user.role, p_artifact, p_to_state
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF p_artifact = 'extracted_field' AND v_row ->> 'field_class' = 'clinical'
     AND v_user.role <> 'clinician' THEN
    RAISE EXCEPTION 'clinical fields need a clinician' USING ERRCODE = 'insufficient_privilege';
  END IF;

  IF p_to_state = 'approved' THEN
    IF v_type.parent_column IS NOT NULL THEN
      EXECUTE format('UPDATE %I SET state = ''superseded'' WHERE %I = $1 AND state = ''approved''',
                     v_type.table_name, v_type.parent_column)
        USING (v_row ->> v_type.parent_column)::uuid;
    END IF;
    EXECUTE format('UPDATE %I SET state = ''approved'', approved_by = $2, '
                   'approved_at = clock_timestamp() WHERE id = $1', v_type.table_name)
      USING p_id, v_user.id;
  ELSIF p_to_state = 'rejected' THEN
    IF p_reason IS NULL OR length(btrim(p_reason)) = 0 THEN
      RAISE EXCEPTION 'a rejection needs a reason' USING ERRCODE = 'check_violation';
    END IF;
    EXECUTE format('UPDATE %I SET state = ''rejected'', rejected_by = $2, '
                   'rejected_at = clock_timestamp(), rejection_reason = $3 WHERE id = $1',
                   v_type.table_name)
      USING p_id, v_user.id, p_reason;
  ELSE
    v_ts_col := p_to_state || '_at';
    IF v_row ? v_ts_col THEN
      EXECUTE format('UPDATE %I SET state = $2, %I = clock_timestamp() WHERE id = $1',
                     v_type.table_name, v_ts_col)
        USING p_id, p_to_state;
    ELSE
      EXECUTE format('UPDATE %I SET state = $2 WHERE id = $1', v_type.table_name)
        USING p_id, p_to_state;
    END IF;
  END IF;

  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('user', v_user.id::text, 'artifact.' || p_to_state, p_artifact, p_id::text,
          CASE WHEN v_type.has_patient THEN (v_row ->> 'patient_id')::uuid END,
          jsonb_build_object('from', v_from, 'to', p_to_state, 'role', v_user.role,
                             'reason_sha256',
                             CASE WHEN p_reason IS NULL THEN NULL
                                  ELSE encode(sha256(convert_to(p_reason, 'UTF8')), 'hex') END));
END
$$;

CREATE FUNCTION resolve_escalation(p_escalation_id uuid, p_session_token text, p_reason text)
  RETURNS uuid
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  v_user users;
  v_esc  escalations;
  v_id   uuid;
BEGIN
  v_user := actor_from_session(p_session_token);
  IF v_user.role <> 'clinician' THEN
    RAISE EXCEPTION 'only a clinician can resolve an escalation'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT * INTO v_esc FROM escalations WHERE id = p_escalation_id;
  IF v_esc.id IS NULL THEN
    RAISE EXCEPTION 'escalation not found' USING ERRCODE = 'no_data_found';
  END IF;
  INSERT INTO escalation_resolutions (escalation_id, resolved_by, reason)
  VALUES (p_escalation_id, v_user.id, p_reason)
  RETURNING id INTO v_id;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('user', v_user.id::text, 'escalation.resolved', 'escalation', p_escalation_id::text,
          v_esc.patient_id,
          jsonb_build_object('resolution_id', v_id, 'role', v_user.role,
                             'reason_sha256', encode(sha256(convert_to(p_reason, 'UTF8')), 'hex')));
  RETURN v_id;
END
$$;

-- Template renders: the human approval is the template version's (design doc section 6).
-- Re-checks at queue time that the version is approved and current.
CREATE FUNCTION queue_patient_message(p_message_id uuid) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  m  patient_messages;
  tv template_versions;
BEGIN
  SELECT * INTO m FROM patient_messages WHERE id = p_message_id FOR UPDATE;
  IF m.id IS NULL THEN
    RAISE EXCEPTION 'message not found' USING ERRCODE = 'no_data_found';
  END IF;
  IF m.kind = 'template' THEN
    SELECT * INTO tv FROM template_versions WHERE id = m.template_version_id;
    IF tv.state IS DISTINCT FROM 'approved' THEN
      RAISE EXCEPTION 'template version is not approved and current'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF m.state <> 'draft' THEN
      RAISE EXCEPTION 'only a draft template render can be queued' USING ERRCODE = 'check_violation';
    END IF;
    UPDATE patient_messages
       SET state = 'queued', approved_by = tv.approved_by, approved_at = tv.approved_at,
           queued_at = clock_timestamp()
     WHERE id = p_message_id;
  ELSE
    IF m.state <> 'approved' THEN
      RAISE EXCEPTION 'a % message must be approved by a clinician before it is queued', m.kind
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    UPDATE patient_messages SET state = 'queued', queued_at = clock_timestamp()
     WHERE id = p_message_id;
  END IF;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('system', session_user, 'patient_message.queued', 'patient_message', p_message_id::text,
          m.patient_id, jsonb_build_object('kind', m.kind, 'channel', m.channel));
END
$$;

-- Records the output-gate decision. A pass is only possible for a queued, approved message whose
-- template (if any) is still approved and current at this moment.
CREATE FUNCTION record_gate_result(p_message_id uuid, p_result text, p_reason_code text)
  RETURNS text
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
DECLARE
  m        patient_messages;
  v_result text := p_result;
  v_reason text := p_reason_code;
BEGIN
  SELECT * INTO m FROM patient_messages WHERE id = p_message_id FOR UPDATE;
  IF m.id IS NULL OR m.state <> 'queued' THEN
    RAISE EXCEPTION 'only a queued message can be gated' USING ERRCODE = 'check_violation';
  END IF;
  IF v_result NOT IN ('pass', 'block', 'error') THEN
    v_result := 'error';
    v_reason := 'gate.bad_result';
  END IF;
  IF v_result = 'pass' AND m.kind = 'template' AND NOT EXISTS (
       SELECT 1 FROM template_versions WHERE id = m.template_version_id AND state = 'approved') THEN
    v_result := 'block';
    v_reason := 'template.not_current';
  END IF;
  UPDATE patient_messages
     SET gate_result = v_result, gate_reason_code = v_reason, gate_checked_at = clock_timestamp(),
         state = CASE WHEN v_result = 'pass' THEN 'sent' ELSE 'blocked' END,
         sent_at = CASE WHEN v_result = 'pass' THEN clock_timestamp() END
   WHERE id = p_message_id;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, patient_id, details)
  VALUES ('system', session_user, 'patient_message.gate', 'patient_message', p_message_id::text,
          m.patient_id, jsonb_build_object('result', v_result, 'reason_code', v_reason));
  RETURN v_result;
END
$$;

-- Stage 1 of the output guard records its verdict here (run by the guard job, Phase 5).
CREATE FUNCTION record_template_guard(p_template_version_id uuid, p_guard_model_id text,
                                      p_verdict text) RETURNS void
  LANGUAGE plpgsql SECURITY DEFINER SET search_path = clinic, pg_temp AS
$$
BEGIN
  UPDATE template_versions
     SET guard_model_id = p_guard_model_id, guard_verdict = p_verdict,
         guard_checked_at = clock_timestamp()
   WHERE id = p_template_version_id AND state = 'draft';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'guard verdicts are recorded on drafts only' USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO audit_log (actor_type, actor_id, action, entity_type, entity_id, details)
  VALUES ('system', session_user, 'template.guard_verdict', 'template_version',
          p_template_version_id::text,
          jsonb_build_object('verdict', p_verdict, 'guard_model_id', p_guard_model_id));
END
$$;

-- ---------------------------------------------------------------------------------------------
-- Grants (H09-C1, H10-C1, H15-C1). Least privilege; no DELETE or TRUNCATE for any service role.
-- ---------------------------------------------------------------------------------------------
REVOKE ALL ON ALL TABLES IN SCHEMA clinic FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA clinic FROM PUBLIC;

-- Backend (clinic_app)
GRANT SELECT ON roles, artifact_types, artifact_transitions TO clinic_app;
GRANT SELECT, INSERT, UPDATE ON
  patients, users, auth_sessions, providers, schedules, slots, appointments, waitlist, encounters,
  notes, note_versions, documents, extracted_fields, orders, results, triage_results, follow_ups,
  referrals, templates, template_versions, patient_messages, outbox
  TO clinic_app;
GRANT SELECT, INSERT ON escalations, consents, sms_mock_outbox TO clinic_app;
GRANT SELECT ON escalation_resolutions, escalation_status TO clinic_app;
GRANT INSERT ON audit_log TO clinic_app;                      -- INSERT only (H15-C1)
GRANT EXECUTE ON FUNCTION clinic_transition(text, uuid, text, text, text),
                          resolve_escalation(uuid, text, text),
                          queue_patient_message(uuid),
                          record_gate_result(uuid, text, text),
                          record_template_guard(uuid, text, text)
  TO clinic_app;

-- Worker / AI jobs (clinic_worker): drafts, escalations, dispatch. No approve, no resolve.
GRANT SELECT ON roles, artifact_types, artifact_transitions, patients, providers, schedules,
  slots, appointments, waitlist, encounters, documents, orders, templates, escalations,
  escalation_resolutions, escalation_status, consents
  TO clinic_worker;
GRANT SELECT, INSERT, UPDATE ON notes, note_versions, extracted_fields, results, triage_results,
  follow_ups, referrals, template_versions, patient_messages, outbox
  TO clinic_worker;
GRANT INSERT ON escalations, sms_mock_outbox TO clinic_worker;
GRANT SELECT ON sms_mock_outbox TO clinic_worker;
GRANT INSERT ON audit_log TO clinic_worker;
GRANT EXECUTE ON FUNCTION queue_patient_message(uuid),
                          record_gate_result(uuid, text, text),
                          record_template_guard(uuid, text, text)
  TO clinic_worker;

RESET ROLE;
