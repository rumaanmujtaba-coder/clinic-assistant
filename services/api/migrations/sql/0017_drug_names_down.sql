SET ROLE clinic_owner;
SET search_path = clinic, public;
DELETE FROM chat_offers WHERE kind = 'drug_readback';
ALTER TABLE chat_offers DROP CONSTRAINT chat_offers_kind_check;
ALTER TABLE chat_offers ADD CONSTRAINT chat_offers_kind_check
  CHECK (kind IN ('slots', 'intake', 'verify', 'appointment'));
ALTER TABLE chat_messages DROP COLUMN drug_names;
DROP TRIGGER template_versions_drug_name_only_readback ON template_versions;
DROP FUNCTION drug_name_slot_only_readback();
CREATE OR REPLACE FUNCTION slot_types() RETURNS text[] LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
$$ SELECT ARRAY['clinic_name', 'date', 'emergency_number', 'emergency_service', 'otp_code',
                'phone_number', 'provider_name', 'time']::text[] $$;
RESET ROLE;
