# Scale check results

- Database `clinic_scale` (PostgreSQL 17.11 (Debian 17.11-1.pgdg12+2), aarch64), 2.07 GiB on disk. Synthetic data only.
- Rows: patients 50,000, encounters 500,000, slots 84,352, appointments 58,098, results 505,508, follow_ups 101,905, note_versions 500,000, audit_log 1,311,172.
- Method: 1000 distinct params per query after 50 warm-up runs; clinic_app role; prepared statements; client wall time over loopback.

| Query | p50 (ms) | p95 (ms) | p99 (ms) | max (ms) | rows (mean) | p95 < 50 ms |
|---|---|---|---|---|---|---|
| patient_by_mrn | 0.06 | 0.232 | 0.394 | 1.833 | 1 | yes |
| patient_by_phone | 0.062 | 0.389 | 0.768 | 1.699 | 1 | yes |
| encounter_history | 1.351 | 7.732 | 15.093 | 159.926 | 10.0 | yes |
| provider_day_schedule | 0.596 | 1.353 | 1.866 | 2.566 | 12.6 | yes |
| lab_trend | 0.461 | 1.062 | 1.43 | 2.493 | 3.5 | yes |
| overdue_follow_ups | 0.736 | 1.226 | 1.317 | 1.442 | 100 | yes |
