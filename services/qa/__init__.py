"""Clinician Q&A over ONE patient's approved record (Phase 11, docs/adr/0027-clinician-qa.md).

Hazard H06 (cross-patient leakage) and rule 3 (drafts never take effect) are enforced here:
every record read goes through `services.qa.records.load_effective_records`, which takes exactly
one patient id and filters on it in SQL; nothing else in this package queries clinical tables.
"""

NOT_IN_RECORD = "Not in record"
