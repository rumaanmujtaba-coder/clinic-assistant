"""The admin dashboard's fixed reference data stays in step with the hazard log (Phase 13)."""

from __future__ import annotations

import re

from services.admin import reference
from services.api.settings import REPO

HAZARD_LOG = REPO / "docs" / "safety" / "hazard-log.md"


def _hazard_log_residual_risks() -> dict[str, str]:
    """RR id -> hazard id, from the 'Known residual risks' table rows."""
    text = HAZARD_LOG.read_text(encoding="utf-8")
    section = text.split("## Known residual risks", 1)[1]
    out = {}
    for line in section.splitlines():
        m = re.match(r"^\|\s*(RR-\d{2})\s*\|[^|]*\|\s*(H\d{2})\s*\|", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def test_residual_risk_ids_match_the_hazard_log():
    logged = _hazard_log_residual_risks()
    assert logged, "no residual-risk rows parsed from the hazard log"
    shown = {r["id"]: r["hazard"] for r in reference.RESIDUAL_RISKS}
    assert shown == logged


def test_residual_risks_carry_only_short_labels():
    for r in reference.RESIDUAL_RISKS:
        assert set(r) == {"id", "hazard", "title", "treatment"}
        assert r["title"] and r["treatment"] and len(r["title"]) < 120


def test_budget_lines_match_adr_0002_envelope():
    resident = sum(x["cap_gib"] for x in reference.BUDGET_LINES if x["resident"])
    assert resident + reference.HEADROOM_GIB <= reference.ENVELOPE_GIB
    assert all(x["services"] for x in reference.BUDGET_LINES)
    # The 4B pair is never resident by default (ADR 0016; rule 15).
    off = {s for x in reference.BUDGET_LINES if not x["resident"] for s in x["services"]}
    assert off == {"clinic-llm", "clinic-guard"}


def test_backend_mounts_only_eval_results_and_snapshot_read_only():
    """Owner 2026-12-08: read-only mounts into the backend for eval/results and the snapshot
    folder only. Anything else (deploy/.env, the repo, a docker socket) must not be mounted."""
    from tests.serving.compose_facts import compose

    backend = compose()["services"]["backend"]
    vols = backend.get("volumes") or []
    assert sorted(vols) == sorted(
        ["../eval/results:/data/eval-results:ro", "../deploy/admin:/data/admin:ro"]
    )
    env = backend["environment"]
    assert env["CLINIC_EVAL_RESULTS_DIR"] == "/data/eval-results"
    assert env["CLINIC_ADMIN_SNAPSHOT"].startswith("/data/admin/")
