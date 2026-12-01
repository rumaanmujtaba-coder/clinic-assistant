-- Reverses 0001. Roles (clinic_owner, clinic_app, clinic_worker) are cluster-wide and shared by
-- every database in the instance (e.g. the test databases), so they are kept.
DROP SCHEMA IF EXISTS clinic CASCADE;
DROP EXTENSION IF EXISTS vector;
