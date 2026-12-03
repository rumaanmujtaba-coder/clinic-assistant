"""Resident model services, their caps and the unload order under memory pressure.

ADR 0002 ("Priority under pressure") as amended by ADR 0015. Unload FIRST -> LAST. The output
guard (and the red-flag classifier it hosts in Phase 5 part 2) is always LAST: if it cannot run,
patient-facing AI messaging stops rather than going out unguarded (CLAUDE.md rules 1 and 2).
Front-desk non-AI paths never depend on any entry here.
"""

from __future__ import annotations

# Unload first -> last. Entries not yet deployed are listed so the order is fixed in advance.
UNLOAD_ORDER: tuple[str, ...] = (
    "document-vision",  # on demand (Phase 10)
    "whisper-batch",  # on demand (notes)
    "clinic-llm",  # staff features first; patient intent falls back to the front desk
    "clinic-embed",
    "clinic-rerank",
    "clinic-tts",
    "clinic-asr",
    "clinic-guard",  # LAST
)

# Measured pool footprint lines for the preflight (GiB), ADR 0015 table. The compose
# CLINIC_POOL_CAP_GIB defaults must equal these (tests/serving/test_serving_config.py).
POOL_CAP_GIB: dict[str, float] = {
    "clinic-llm": 11.5,
    "clinic-guard": 13.0,
    # Standalone profile only (ADR 0016 §6): config lines, NOT measured yet (0.03 x 121.7 GiB GPU
    # + ~3.5 GiB vLLM host overhead). Re-set from scripts.serving.measure on the first start.
    "clinic-embed": 7.5,
    "clinic-rerank": 7.5,
}
HEADROOM_GIB = 6.0


def unload_plan(running: list[str]) -> list[str]:
    """Order in which to stop the running services under pressure (guard last). Unknown
    services are stopped first: anything not in the plan is not a protected service."""
    rank = {name: i for i, name in enumerate(UNLOAD_ORDER)}
    return sorted(running, key=lambda n: (rank.get(n, -1), n))
