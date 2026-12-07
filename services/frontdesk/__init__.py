"""Non-AI front desk (Phase 6 part 2a, ADR 0021): scheduling, waitlist backfill, identity
verification for the web, outbound confirmations through the gate, staff messages, staff queue.

Nothing in this package calls a model service (H13-C1): these paths keep working when every AI
service is down.
"""
