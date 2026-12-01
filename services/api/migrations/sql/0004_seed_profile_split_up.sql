-- 0004: the seed-only transition path leaves the production chain (ADR 0010 §9).
-- Databases migrated before the split got clinic.seed_transition from 0002. Drop it here, so that
-- every database at alembic head (the production profile) is free of it. Seed/dev databases get
-- it back only through the seed profile (services/api/migrations/seed/).
SET search_path = clinic, public;
DROP FUNCTION IF EXISTS seed_transition(text, text, uuid[], uuid[], timestamptz[]);
