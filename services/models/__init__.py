"""Model-serving client library (Phase 4, ADR 0015).

Every call goes through `ModelClient`: per-attempt timeout, bounded retries, a circuit breaker,
and a `ModelCallRecord` (model id, pinned revision, prompt version, hashes, outcome) handed to a
recorder for EVERY call, including failures (CLAUDE.md rule 4; feeds the audit log).
`GuardClient` implements the safety core's `RuntimeGuard` / `ModelGuard` protocols and never
raises: any fault returns "error", which the outbound gate treats as a block plus a front-desk
alert (fail closed; CLAUDE.md rule 1).
"""
