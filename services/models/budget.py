"""Resident model services, their caps and the unload order under memory pressure.

ADR 0002 ("Priority under pressure") as amended by ADR 0015. Unload FIRST -> LAST. The output
guard (and the red-flag classifier it hosts in Phase 5 part 2) is always LAST: if it cannot run,
patient-facing AI messaging stops rather than going out unguarded (CLAUDE.md rules 1 and 2).
Front-desk non-AI paths never depend on any entry here.
"""

from __future__ import annotations

from dataclasses import dataclass

# Unload first -> last. Entries not yet deployed are listed so the order is fixed in advance.
UNLOAD_ORDER: tuple[str, ...] = (
    "document-vision",  # on demand (Phase 10)
    "whisper-batch",  # on demand (notes)
    "clinic-llm",  # staff features first; patient intent falls back to the front desk
    "clinic-chat",  # standalone 30B (dedicated host only, ADR 0017); same position as clinic-llm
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
    # Standalone profile on a dedicated Spark (ADR 0017): config line, NOT measured.
    "clinic-chat": 40.0,
    # Speech (Phase 7 part 1, ADR 0025; ADR 0002 amended 2026-12-07). Measured 2026-12-07:
    # clinic-asr 3.43 GiB (GPU 2.05 + host 1.38), clinic-tts 3.22 GiB (GPU 1.00 + host 2.22,
    # incl. the G2P worker process).
    "clinic-asr": 4.0,
    "clinic-tts": 4.0,
}
HEADROOM_GIB = 6.0


# Per-profile declared budgets (ADR 0017). The SHARED budget is the one on spark-214e and every
# profile except `standalone`; its thresholds are those of ADR 0002/0015 and are unchanged. The
# STANDALONE budget applies only to a fresh, dedicated Spark (refused elsewhere by the
# entrypoint's CLINIC_REQUIRE_DEDICATED check).


@dataclass(frozen=True)
class ProfileBudget:
    name: str
    max_util_per_service: float  # --gpu-memory-utilization ceiling for any one service
    max_util_total: float  # sum over the profile's GPU services
    envelope_gib: float  # declared resident envelope (GPU + host overhead + infra)


SHARED_BUDGET = ProfileBudget("shared", 0.12, 0.13, 28.0)
STANDALONE_BUDGET = ProfileBudget("standalone", 0.32, 0.40, 80.0)
PROFILE_BUDGETS = {b.name: b for b in (SHARED_BUDGET, STANDALONE_BUDGET)}


def budget_for(compose_service: dict) -> ProfileBudget:
    """`standalone` profile -> its own budget; everything else (default, app, standalone-4b) ->
    the shared budget."""
    return STANDALONE_BUDGET if compose_service.get("profiles") == ["standalone"] else SHARED_BUDGET


def unload_plan(running: list[str]) -> list[str]:
    """Order in which to stop the running services under pressure (guard last). Unknown
    services are stopped first: anything not in the plan is not a protected service."""
    rank = {name: i for i, name in enumerate(UNLOAD_ORDER)}
    return sorted(running, key=lambda n: (rank.get(n, -1), n))
