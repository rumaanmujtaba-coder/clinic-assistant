-- 0017 drug names (Phase 14, ADR 0029 §7; owner conditions 2026-12-08, rule 1).
--
-- 1. `drug_name` joins the closed slot-type set (services/safety/slots.py SLOT_TYPES must equal
--    slot_types(); tests/safety/test_h04_free_text_in_slot.py). Its value is minted only by a
--    formulary lookup (services.safety.provenance.formulary_drug_slot), never from caller text.
-- 2. ONE template may declare it: a template version whose slot schema contains a drug_name slot
--    is refused unless its template key is voice.drug_readback, and that template may declare
--    exactly one slot, drug_name (owner condition 2: one dedicated template).
-- 3. chat_messages.drug_names: the post-ASR / typed drug-name correction of a PATIENT line
--    (staff-facing only: marked text, mentions, versions). Written with the line (append-only).
-- No '%' or ':name' tokens appear outside function bodies; the file is executed as one script.
SET ROLE clinic_owner;
SET search_path = clinic, public;

CREATE OR REPLACE FUNCTION slot_types() RETURNS text[] LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT ARRAY['clinic_name', 'date', 'drug_name', 'emergency_number', 'emergency_service',
                'otp_code', 'phone_number', 'provider_name', 'time']::text[] $$;

CREATE FUNCTION drug_name_slot_only_readback() RETURNS trigger
  LANGUAGE plpgsql SET search_path = clinic, pg_temp AS
$$
DECLARE
  k text;
BEGIN
  IF EXISTS (SELECT 1 FROM jsonb_each_text(NEW.slot_schema) s(name, typ) WHERE s.typ = 'drug_name')
  THEN
    SELECT key INTO k FROM templates WHERE id = NEW.template_id;
    IF k IS DISTINCT FROM 'voice.drug_readback'
       OR NEW.slot_schema <> '{"drug_name": "drug_name"}'::jsonb THEN
      RAISE EXCEPTION 'drug_name slot is allowed only in voice.drug_readback (ADR 0029)'
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END
$$;
CREATE TRIGGER template_versions_drug_name_only_readback
  BEFORE INSERT OR UPDATE OF slot_schema, template_id ON template_versions
  FOR EACH ROW EXECUTE FUNCTION drug_name_slot_only_readback();

ALTER TABLE chat_messages ADD COLUMN drug_names jsonb
  CHECK (drug_names IS NULL OR (role = 'patient' AND jsonb_typeof(drug_names) = 'object'));

-- 4. the read-back is a constrained offer like the others (answer 1 = yes, 2 = no).
ALTER TABLE chat_offers DROP CONSTRAINT chat_offers_kind_check;
ALTER TABLE chat_offers ADD CONSTRAINT chat_offers_kind_check
  CHECK (kind IN ('slots', 'intake', 'verify', 'appointment', 'drug_readback'));

RESET ROLE;
