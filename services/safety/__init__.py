"""Deterministic safety core (Phase 5 part 1, ADR 0013).

- `services.safety.redflag`: red-flag rules engine (CLAUDE.md rule 2), lexicon in English, Urdu
  script, Roman Urdu and ASR transliteration.
- `services.safety.escalation`: emergency and nurse-review actions.
- `services.safety.templates`: template registry (display + TTS forms, typed slots, approval).
- `services.safety.gate`: the single outbound gate every patient message passes (rule 1).
- `services.safety.identity`: identity verification before any PHI disclosure.

No module here calls a model or the network. Model-based checks (classifier, guard) come in
Phase 5 part 2 behind the interfaces defined here.
"""
