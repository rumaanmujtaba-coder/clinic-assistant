"""Fixed reference data shown by the admin dashboard.

- ADR 0002 memory budget (as amended by ADR 0016 and ADR 0025): the declared envelope, headroom
  and alert thresholds, and the per-service pool lines. A change here is an owner decision
  (CLAUDE.md rule 13), never a dashboard tweak.
- Known residual risks: id + short title + planned treatment, mirrored from
  docs/safety/hazard-log.md (tests/admin/test_admin_reference.py keeps the ids in step).
"""

from __future__ import annotations

ENVELOPE_GIB = 28.0
HEADROOM_GIB = 6.0
ALERT_MEM_AVAILABLE_GIB = 8.0  # ADR 0002 "Monitoring": alert below this
SWAP_GROWTH_WINDOW_S = 15 * 60  # ADR 0002: alert on swap growth over 15 minutes
SERVICE_CAP_ALERT_SHARE = 0.95  # ADR 0002: alert on any service above 95 % of its line

# Pool lines (GiB). `resident`: counted against the envelope in the default deployment.
# The 4B pair is off by default (standalone-4b profile, ADR 0016; rule 15) and never probed here.
BUDGET_LINES: tuple[dict, ...] = (
    {"line": "asr", "services": ["clinic-asr"], "cap_gib": 4.0, "resident": True},
    {"line": "tts", "services": ["clinic-tts"], "cap_gib": 4.0, "resident": True},
    {
        "line": "infra",
        "services": [
            "clinic-postgres",
            "clinic-valkey",
            "clinic-backend",
            "clinic-gateway",
            "clinic-egress",
        ],
        "cap_gib": 4.0,
        "resident": True,
    },
    {"line": "llm_4b", "services": ["clinic-llm"], "cap_gib": 13.0, "resident": False},
    {"line": "guard_4b", "services": ["clinic-guard"], "cap_gib": 2.0, "resident": False},
)

RESIDUAL_RISKS: tuple[dict, ...] = (
    {
        "id": "RR-01",
        "hazard": "H15",
        "title": "Audit-log tail truncation is undetectable from the table alone",
        "treatment": "Head-hash anchoring outside the database + scheduled verifier (open)",
    },
    {
        "id": "RR-02",
        "hazard": "H11",
        "title": "Host services on wildcard addresses are reachable from our containers",
        "treatment": "Phase 16: host firewall rules with a probe test",
    },
    {
        "id": "RR-03",
        "hazard": "H03",
        "title": "No independent second reviewer for template overrides",
        "treatment": "Phase 17: guard B approval-prompt bias fix + independent re-check",
    },
)
