"""Red-flag rules engine. See engine.py and lexicon.yaml (ADR 0013)."""

from services.safety.redflag.engine import (
    ClassifierOutcome,
    ClassifierStatus,
    EscalationLatch,
    Hit,
    RedFlagResult,
    Route,
    combine,
    evaluate,
    lexicon,
    route_for,
    rules_escalates,
    rules_route,
    rules_triage_standin,
)

__all__ = [
    "ClassifierOutcome",
    "ClassifierStatus",
    "EscalationLatch",
    "Hit",
    "RedFlagResult",
    "Route",
    "combine",
    "evaluate",
    "lexicon",
    "route_for",
    "rules_escalates",
    "rules_route",
    "rules_triage_standin",
]
