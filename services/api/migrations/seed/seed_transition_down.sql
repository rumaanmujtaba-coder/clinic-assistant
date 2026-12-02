-- Remove the seed profile (ADR 0010 §9).
SET search_path = clinic, public;
DROP FUNCTION IF EXISTS seed_transition(text, text, uuid[], uuid[], timestamptz[]);
DROP FUNCTION IF EXISTS seed_approve_template(uuid, uuid);
