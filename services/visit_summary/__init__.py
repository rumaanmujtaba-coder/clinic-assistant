"""Clinician-approved bilingual after-visit summary (own feature 2; ADR 0007 (a), ADR 0034).

- `facts`: the database facts of one encounter (visit date, clinician, tests ordered by name,
  referral specialties, approved follow-ups, the next appointment) and its APPROVED note.
- `draft`: the 30B drafts ONLY the administrative "next steps", in English and Urdu, each with a
  verbatim quote of the note it rests on (rule 4); unsupported steps are dropped.
- `compose`: the fixed structure. Dates, names, tests, referrals and the follow-up come from the
  database, never from the model; the safety-net line is the approved `avs.safety_net` template.
- `checks`: the deterministic checks (dose, drug, diagnosis, prescription, result disclosure,
  lab values) AND guard B on every draft and every edit; anything else blocks (fail closed).
- `api`: the clinician review queue (draft, edit, approve or reject EACH language) and the
  verified patient's view of the approved languages.
"""
