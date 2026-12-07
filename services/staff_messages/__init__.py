"""Staff-written messages to patients: deterministic checks AND guard B (ADR 0022).

Kept out of services.frontdesk on purpose: that package is the non-AI front desk and must reach
no model module (H13-C1). This package depends on guard B and fails closed without it.
"""
