"""Admin dashboard (Phase 13): read-only operations, AI-quality and system-health views.

Admin role only, every view audited, counts and ids only (never message text or patient details,
never secrets). Audit-log-derived figures come from an operator snapshot (`scripts.admin.snapshot`)
because the backend's database role may only INSERT into audit_log (H15-C1).
"""
