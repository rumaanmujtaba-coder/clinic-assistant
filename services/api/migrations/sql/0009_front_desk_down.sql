-- Reverse 0009 (dev only). Refuses if staff messages or alerts were recorded (append-only).
SET ROLE clinic_owner;
SET search_path = clinic, public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM staff_messages) OR EXISTS (SELECT 1 FROM staff_alerts) THEN
    RAISE EXCEPTION '0009 down: staff messages or alerts are recorded';
  END IF;
END
$$;

DROP TABLE patient_web_sessions;
DROP TABLE staff_messages;
DROP TABLE staff_alerts;
DROP TABLE waitlist_offers;
ALTER TABLE appointments DROP CONSTRAINT appointments_booked_via_check;
ALTER TABLE appointments ADD CONSTRAINT appointments_booked_via_check
  CHECK (booked_via IN ('web', 'chat', 'voice', 'phone', 'front_desk'));
ALTER TABLE waitlist DROP COLUMN specialty;

RESET ROLE;
