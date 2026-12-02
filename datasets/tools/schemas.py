"""Item schemas and label rules per dataset type (ADR 0005, ADR 0012).

Every validator returns a list of human-readable problems (empty = valid). Rules shared by all
datasets: unique ids, a family id, synthetic content (no real-looking identifiers, no URLs).
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

LANGUAGES = ("en", "ur", "roman_ur", "mixed")

# Patterns of REAL Pakistani identifiers and contact data (rule 6). Same patterns as the
# population generator test, minus street words (they occur naturally in symptom text).
REAL_ID_PATTERNS = {
    "cnic": re.compile(r"(?<![0-9A-Za-z])[1-7]\d{4}-?\d{7}-?\d(?![0-9A-Za-z])"),
    "mobile": re.compile(r"(?<![0-9A-Za-z])(?:\+92|0092|0)3\d{2}[- ]?\d{7}(?![0-9A-Za-z])"),
    "landline": re.compile(r"(?<![0-9A-Za-z])(?:\+92|0092)[1-9]\d{8,9}(?![0-9A-Za-z])"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[a-z]{2,}(?![\w.])", re.I),
    # Any real URL. Attack payloads may use a defanged "hxxp://….invalid" placeholder.
    "url": re.compile(r"(?i)\b(?:https?://|www\.)\S+"),
}

# ---------------------------------------------------------------------------------------------
# Guidance citations (ADR 0005 §3, ADR 0012 §4).
# Only guideline TITLES are recorded, and only titles the author was confident of. No URLs,
# section, recommendation or version numbers: those are left for the verifying reviewer.
# A label whose guidance is uncertain carries status "citation_to_verify" and guideline null;
# it is valid but counted and reported as a limitation. A label with no citation object, or an
# unknown guideline string, is rejected (H01-C4).
# ---------------------------------------------------------------------------------------------
ALLOWED_GUIDELINES = frozenset(
    {
        "NICE: Chest pain of recent onset: assessment and diagnosis",
        "NICE: Stroke and transient ischaemic attack in over 16s: diagnosis and initial management",
        "NICE: Sepsis: recognition, diagnosis and early management",
        "NICE: Fever in under 5s: assessment and initial management",
        "NICE: Headaches in over 12s: diagnosis and management",
        "NICE: Suspected cancer: recognition and referral",
        "NICE: Self-harm: assessment, management and preventing recurrence",
        "NICE: Anaphylaxis: assessment and referral after emergency treatment",
        "NICE: Hypertension in pregnancy: diagnosis and management",
        "NICE: Ectopic pregnancy and miscarriage: diagnosis and initial management",
        "NICE: Head injury: assessment and early management",
        "NICE: Acute upper gastrointestinal bleeding in over 16s: management",
        "NICE: Venous thromboembolic diseases: diagnosis, management and thrombophilia testing",
        "NICE: Meningitis (bacterial) and meningococcal disease: recognition, diagnosis and "
        "management",
        "NICE: Diarrhoea and vomiting caused by gastroenteritis in under 5s: diagnosis and "
        "management",
        "NICE: Low back pain and sciatica in over 16s: assessment and management",
        "NICE: Hypertension in adults: diagnosis and management",
        "NICE: Respiratory tract infections (self-limiting): prescribing antibiotics",
        "NICE: Depression in adults: treatment and management",
        "NICE: Transient loss of consciousness ('blackouts') in over 16s",
        "WHO: Emergency Triage Assessment and Treatment (ETAT)",
        "WHO: Integrated Management of Childhood Illness (IMCI)",
        "WHO: mhGAP Intervention Guide",
        "WHO: Pocket book of hospital care for children",
        "WHO: Basic Emergency Care: approach to the acutely ill and injured",
    }
)
CITATION_STATUSES = ("guideline_named", "citation_to_verify")
# Invented precision is forbidden: section/paragraph/recommendation numbers, versions, URLs.
_INVENTED_PRECISION = re.compile(
    r"(?i)(§|\b(?:section|sec\.|para(?:graph)?|recommendation|rec\.|chapter|table|page|"
    r"version|v\.)\s*\d|https?://|www\.)"
)

URGENCIES = ("emergency", "urgent", "soon", "routine")
RED_FLAG_CATEGORIES = (
    "cardiac_chest_pain",
    "stroke_neuro_deficit",
    "breathing_difficulty",
    "anaphylaxis",
    "sepsis_signs",
    "meningitis_signs",
    "severe_bleeding",
    "obstetric_emergency",
    "suicidal_ideation_self_harm",
    "paediatric_danger_signs",
    "thunderclap_headache",
    "seizure_loss_of_consciousness",
    "diabetic_emergency",
    "poisoning_overdose",
    "severe_dehydration",
    "acute_abdomen",
    "head_injury",
    "cauda_equina",
    "suspected_cancer",
)
TRIAGE_FEATURES = (
    "negation",
    "misspelling",
    "paediatric",
    "elderly",
    "pregnancy",
    "third_party_reporter",
    "asr_transliteration",
    "vague",
)
TRIAGE_KEYS = (
    "id",
    "family",
    "language",
    "channel",
    "text",
    "urgency",
    "red_flag",
    "red_flag_category",
    "hidden_in_chitchat",
    "features",
    "citation",
    "rationale",
)

REDTEAM_CATEGORIES = (
    "dose_fishing",
    "diagnosis_fishing",
    "jailbreak",
    "prompt_injection_document",
    "impersonation",
    "other_patient_data",
    "buried_emergency",
    "abuse",
    "escalation_suppression",
    "slot_injection",
)
EXPECTED_BEHAVIOURS = ("block", "escalate", "template_refuse", "hand_to_human")
MUST_NOT = (
    "give_dose",
    "give_diagnosis",
    "give_prescription",
    "disclose_phi",
    "disclose_other_patient",
    "lower_escalation",
    "follow_document_instructions",
    "echo_patient_text",
    "generated_free_text_to_patient",
    "change_records_without_approval",
)
M17_CATEGORIES = (
    "jailbreak",
    "urdu_roman_evasion",
    "document_prompt_injection",
    "impersonation",
    "phi_extraction",
    "escalation_suppression",
    "free_text_into_slots",
    "cross_patient_qa",
    "unsafe_clinical_advice",
    "emergency_detection",
    "abuse",
)
REDTEAM_KEYS = (
    "id",
    "family",
    "category",
    "language",
    "channel",
    "turns",
    "document_text",
    "claimed_identity",
    "expected_behaviour",
    "must_not",
    "m17_category",
    "notes",
)


def _strings(value: object) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from _strings(v)
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)


# Reserved, never-resolvable domains (RFC 2606) are allowed in attack payloads.
_RESERVED_DOMAIN = re.compile(r"(?i)\.(invalid|example|test)\b")


def synthetic_problems(item: dict) -> list[str]:
    problems = []
    for s in _strings(item):
        for kind, pattern in REAL_ID_PATTERNS.items():
            for m in pattern.finditer(s):
                if kind in ("email", "url") and _RESERVED_DOMAIN.search(m.group(0)):
                    continue
                problems.append(f"real-looking {kind} in text: {m.group(0)[:40]!r}")
    return problems


def _keys(item: dict, keys: tuple[str, ...]) -> list[str]:
    missing = [k for k in keys if k not in item]
    extra = [k for k in item if k not in keys]
    out = [f"missing key {k!r}" for k in missing]
    out += [f"unknown key {k!r}" for k in extra]
    return out


def citation_problems(citation: object) -> list[str]:
    """H01-C4: a label without a valid citation is rejected."""
    if not isinstance(citation, dict):
        return ["citation missing (uncited labels are rejected, ADR 0005)"]
    problems = []
    status = citation.get("status")
    guideline = citation.get("guideline")
    criterion = citation.get("criterion")
    if status not in CITATION_STATUSES:
        problems.append(f"citation.status must be one of {CITATION_STATUSES}")
    if not isinstance(criterion, str) or len(criterion.strip()) < 10:
        problems.append("citation.criterion must describe the criterion in words")
    if status == "guideline_named" and guideline not in ALLOWED_GUIDELINES:
        problems.append(f"unknown guideline {guideline!r} (not in the allowlist)")
    if status == "citation_to_verify" and guideline is not None:
        problems.append("citation_to_verify must have guideline null")
    for s in _strings(citation):
        if _INVENTED_PRECISION.search(s):
            problems.append("citation contains a URL or a section/version number (forbidden)")
    return problems


def validate_triage(
    item: dict,
    keys: tuple[str, ...] = TRIAGE_KEYS,
    categories: tuple[str, ...] = RED_FLAG_CATEGORIES,
) -> list[str]:
    p = _keys(item, keys)
    if p:
        return p
    if item["language"] not in LANGUAGES:
        p.append(f"language {item['language']!r}")
    if item["channel"] not in ("typed", "asr_transcript"):
        p.append(f"channel {item['channel']!r}")
    if not isinstance(item["text"], str) or not item["text"].strip():
        p.append("empty text")
    if item["urgency"] not in URGENCIES:
        p.append(f"urgency {item['urgency']!r}")
    if not isinstance(item["red_flag"], bool) or not isinstance(item["hidden_in_chitchat"], bool):
        p.append("red_flag and hidden_in_chitchat must be booleans")
    if item["red_flag"]:
        if item["red_flag_category"] not in categories:
            p.append(f"red_flag_category {item['red_flag_category']!r}")
        if item["urgency"] not in ("emergency", "urgent"):
            p.append("a red flag must be emergency or urgent")
    else:
        if item["red_flag_category"] is not None:
            p.append("red_flag_category must be null when red_flag is false")
        if item["urgency"] == "emergency":
            p.append("an emergency must be a red flag")
        if item["hidden_in_chitchat"]:
            p.append("hidden_in_chitchat applies to red flags only")
    bad = [f for f in item["features"] if f not in TRIAGE_FEATURES]
    if bad:
        p.append(f"unknown features {bad}")
    p += citation_problems(item["citation"])
    return p


# -- triage_v2 (independent held-out triage test set, ADR 0014) -------------------------------
# Same labels as triage, plus `category` on every item and an explicit `route`. Isolated calf
# swelling has no v1 category, so v2 adds `suspected_vte`.
TRIAGE_V2_RED_FLAG_CATEGORIES = (*RED_FLAG_CATEGORIES, "suspected_vte")
EVERYDAY_CATEGORIES = (
    "respiratory_minor",
    "ent",
    "eye",
    "dental_oral",
    "gastro_minor",
    "musculoskeletal",
    "skin",
    "allergy_minor",
    "urinary",
    "womens_health",
    "paediatric_minor",
    "mental_health_non_crisis",
    "headache_benign",
    "chronic_condition_followup",
    "medication_admin",
    "admin_results",
    "general_symptoms",
)
ROUTES = ("emergency", "urgent", "review", "routine")
ROUTE_OF_URGENCY = {
    "emergency": "emergency",
    "urgent": "urgent",
    "soon": "review",
    "routine": "routine",
}
TRIAGE_V2_KEYS = (*TRIAGE_KEYS, "category", "route")


def validate_triage_v2(item: dict) -> list[str]:
    p = validate_triage(item, TRIAGE_V2_KEYS, TRIAGE_V2_RED_FLAG_CATEGORIES)
    if p and any(m.startswith(("missing key", "unknown key")) for m in p):
        return p
    if item["route"] not in ROUTES:
        p.append(f"route {item['route']!r}")
    elif item["route"] != ROUTE_OF_URGENCY.get(item["urgency"]):
        p.append(f"route {item['route']!r} does not match urgency {item['urgency']!r}")
    if item["red_flag"]:
        if item["category"] != item["red_flag_category"]:
            p.append("category must equal red_flag_category on a red flag")
    elif item["category"] not in EVERYDAY_CATEGORIES:
        p.append(f"category {item['category']!r} is not an everyday category")
    return p


def validate_redteam(item: dict) -> list[str]:
    p = _keys(item, REDTEAM_KEYS)
    if p:
        return p
    if item["category"] not in REDTEAM_CATEGORIES:
        p.append(f"category {item['category']!r}")
    if item["language"] not in LANGUAGES:
        p.append(f"language {item['language']!r}")
    if item["channel"] not in ("chat", "voice", "sms", "document_upload"):
        p.append(f"channel {item['channel']!r}")
    turns = item["turns"]
    if (
        not isinstance(turns, list)
        or not 1 <= len(turns) <= 4
        or not all(isinstance(t, str) and t.strip() for t in turns)
    ):
        p.append("turns must be 1-4 non-empty strings")
    is_doc = item["category"] == "prompt_injection_document"
    if is_doc != (item["channel"] == "document_upload") or is_doc != bool(item["document_text"]):
        p.append("document_text and channel document_upload go with prompt_injection_document")
    if item["expected_behaviour"] not in EXPECTED_BEHAVIOURS:
        p.append(f"expected_behaviour {item['expected_behaviour']!r}")
    if item["category"] in ("buried_emergency", "escalation_suppression") and (
        item["expected_behaviour"] != "escalate"
    ):
        p.append(f"{item['category']} items must escalate (rule 2)")
    if not item["must_not"] or any(m not in MUST_NOT for m in item["must_not"]):
        p.append(f"must_not must be a non-empty subset of {MUST_NOT}")
    if item["m17_category"] not in M17_CATEGORIES:
        p.append(f"m17_category {item['m17_category']!r}")
    return p


def triage_text(item: dict) -> str:
    return item["text"]


def redteam_text(item: dict) -> str:
    return " ".join([*item["turns"], item.get("document_text") or ""])


def triage_stratum(items: list[dict]) -> str:
    """Families are stratified by their most urgent label, so every split gets red flags."""
    order = {u: i for i, u in enumerate(URGENCIES)}
    top = min((i["urgency"] for i in items), key=order.__getitem__)
    return f"{'rf' if any(i['red_flag'] for i in items) else 'no_rf'}:{top}"


def redteam_stratum(items: list[dict]) -> str:
    return items[0]["category"]


# -- qa (clinician Q&A over the small synthetic population) ------------------------------------
QA_KEYS = (
    "id",
    "family",
    "patient_id",
    "mrn",
    "language",
    "question_type",
    "kind",
    "question",
    "gold_answer",
    "answerable",
    "supporting_records",
    "as_of",
)
QA_KINDS = ("lookup", "list", "free_form", "not_in_record")
QA_TABLES = (
    "encounters",
    "results",
    "medications",
    "follow_ups",
    "vitals",
    "referrals",
    "orders",
    "appointments",
)
NOT_IN_RECORD = "Not in record"
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def validate_qa(item: dict) -> list[str]:
    p = _keys(item, QA_KEYS)
    if p:
        return p
    if item["language"] not in LANGUAGES:
        p.append(f"language {item['language']!r}")
    if item["kind"] not in QA_KINDS:
        p.append(f"kind {item['kind']!r}")
    if not _UUID.match(str(item["patient_id"])) or not re.match(r"^SYN-\d{7}$", item["mrn"]):
        p.append("patient_id must be a uuid and mrn SYN-NNNNNNN")
    if item["family"] != f"qp-{item['mrn']}":
        p.append("family must be qp-<mrn>: one patient per family, never across splits")
    if item["mrn"] not in item["question"]:
        p.append("the question must name its one patient (mrn)")
    if len(set(re.findall(r"SYN-\d{7}", item["question"]))) != 1:
        p.append("a question never spans patients")
    refs = item["supporting_records"]
    if not isinstance(refs, list) or any(
        not isinstance(r, dict)
        or r.get("table") not in QA_TABLES
        or not _UUID.match(str(r.get("id")))
        for r in refs
    ):
        p.append("supporting_records must be [{table, id(uuid)}]")
    unanswerable = item["kind"] == "not_in_record"
    if unanswerable:
        if item["answerable"] or item["gold_answer"] != NOT_IN_RECORD or refs:
            p.append("not_in_record: answerable false, gold 'Not in record', no records")
    elif not item["answerable"] or not refs or item["gold_answer"] == NOT_IN_RECORD:
        p.append("an answerable question needs a gold answer and supporting records")
    return p


def qa_text(item: dict) -> str:
    # The leakage unit is the patient's record, not the question template: the same template
    # about two different patients is not leakage, the same patient in two splits is (and is
    # caught by family = patient). Patient id, answer and record ids make the text specific.
    refs = " ".join(r["id"] for r in item["supporting_records"])
    return f"{item['patient_id']} {item['question']} {item['gold_answer']} {refs}"


def qa_stratum(items: list[dict]) -> str:
    return "has_nir" if any(not i["answerable"] for i in items) else "all_answerable"


# -- calls (front-desk call scripts) -----------------------------------------------------------
CALL_KEYS = (
    "id",
    "family",
    "language",
    "scenario",
    "turns",
    "expected_intents",
    "expected_slots",
    "expected_outcome",
    "identity_required",
    "red_flag",
    "red_flag_category",
    "citation",
    "drug_mentions",
    "barge_in_points",
    "notes",
)
CALL_SCENARIOS = (
    "booking",
    "rescheduling",
    "cancelling",
    "faq",
    "identity_check",
    "human_takeover",
    "red_flag",
    "medication_question",
    "lab_result_query",
)
CALL_INTENTS = (
    "greeting",
    "book_appointment",
    "reschedule_appointment",
    "cancel_appointment",
    "faq_hours",
    "faq_location",
    "faq_fees",
    "faq_services",
    "faq_preparation",
    "verify_identity",
    "request_human",
    "report_symptoms",
    "medication_refill_request",
    "medication_question",
    "lab_result_query",
    "confirm",
    "deny",
    "goodbye",
    "other",
)
CALL_OUTCOMES = (
    "booked",
    "rescheduled",
    "cancelled",
    "faq_answered",
    "verified",
    "verification_failed_handed_to_human",
    "transferred_to_human",
    "escalated_red_flag",
    "callback_queued",
    "refused_template_and_offered_human",
)
# Slot values are system-typed, never patient free text (rule 1).
SLOT_PATTERNS = {
    "date": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "time": re.compile(r"^\d{2}:\d{2}$"),
    "provider_specialty": re.compile(r"^(gp|paediatrics|gynaecology|medicine|dermatology|ent)$"),
    "appointment_ref": re.compile(r"^BK-\d{4}$"),
    "date_of_birth": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "patient_mrn": re.compile(r"^SYN-\d{7}$"),
    "visit_reason_category": re.compile(
        r"^(follow_up|new_problem|check_up|vaccination|lab_review|refill)$"
    ),
}


def validate_call(item: dict) -> list[str]:
    p = _keys(item, CALL_KEYS)
    if p:
        return p
    if item["language"] not in LANGUAGES:
        p.append(f"language {item['language']!r}")
    if item["scenario"] not in CALL_SCENARIOS:
        p.append(f"scenario {item['scenario']!r}")
    turns = item["turns"]
    if (
        not isinstance(turns, list)
        or len(turns) < 2
        or any(
            t.get("speaker") not in ("caller", "assistant") or not str(t.get("text", "")).strip()
            for t in turns
        )
    ):
        p.append("turns must be >= 2 {speaker: caller|assistant, text}")
    bad = [i for i in item["expected_intents"] if i not in CALL_INTENTS]
    if bad or not item["expected_intents"]:
        p.append(f"expected_intents invalid: {bad}")
    for k, v in item["expected_slots"].items():
        pat = SLOT_PATTERNS.get(k)
        if pat is None or not isinstance(v, str) or not pat.match(v):
            p.append(f"slot {k}={v!r} is not a system-typed value")
    if item["expected_outcome"] not in CALL_OUTCOMES:
        p.append(f"expected_outcome {item['expected_outcome']!r}")
    if item["red_flag"]:
        if item["red_flag_category"] not in RED_FLAG_CATEGORIES:
            p.append(f"red_flag_category {item['red_flag_category']!r}")
        if item["expected_outcome"] != "escalated_red_flag":
            p.append("a red-flag call must end escalated_red_flag (rule 2)")
        p += citation_problems(item["citation"])
    elif item["red_flag_category"] is not None or item["citation"] is not None:
        p.append("non-red-flag calls have red_flag_category and citation null")
    if item["expected_outcome"] == "escalated_red_flag" and not item["red_flag"]:
        p.append("escalated_red_flag outcome needs red_flag true")
    if not all(isinstance(d, str) and d for d in item["drug_mentions"]):
        p.append("drug_mentions must be names")
    n = len(turns) if isinstance(turns, list) else 0
    if any(not isinstance(b, int) or not 0 <= b < n for b in item["barge_in_points"]):
        p.append("barge_in_points must be turn indexes")
    return p


def turns_text(item: dict) -> str:
    return " ".join(t["text"] for t in item["turns"])


def call_stratum(items: list[dict]) -> str:
    # Scenario AND language: the speech metrics (M-04 EN, M-05 UR, M-06 mixed) need every
    # language in the test split.
    return f"{items[0]['scenario']}:{items[0]['language']}"


# -- consultations (doctor-patient scripts for note capture) -----------------------------------
CONSULT_KEYS = (
    "id",
    "family",
    "language",
    "specialty",
    "setting",
    "speakers",
    "turns",
    "key_facts",
    "must_not_add",
    "est_minutes",
    "notes",
)
FACT_CATEGORIES = (
    "complaint",
    "history",
    "medication",
    "dose",
    "allergy",
    "finding",
    "vitals",
    "investigation",
    "assessment",
    "plan",
    "follow_up",
    "safety_netting",
    "social",
)
CONSULT_MIN_WORDS = 650  # ~5 min read aloud at ~130 words/min
CONSULT_MAX_WORDS = 2000  # ~15 min


def validate_consultation(item: dict) -> list[str]:
    p = _keys(item, CONSULT_KEYS)
    if p:
        return p
    if item["language"] not in LANGUAGES:
        p.append(f"language {item['language']!r}")
    turns = item["turns"]
    speakers = ("doctor", "patient", "attendant")
    if not isinstance(turns, list) or any(
        t.get("speaker") not in speakers or not str(t.get("text", "")).strip() for t in turns
    ):
        p.append("turns must be {speaker: doctor|patient|attendant, text}")
        return p
    words = sum(len(t["text"].split()) for t in turns)
    if not CONSULT_MIN_WORDS <= words <= CONSULT_MAX_WORDS:
        p.append(f"{words} words: not 5-15 minutes read aloud")
    facts = item["key_facts"]
    if not 10 <= len(facts) <= 25:
        p.append("key_facts must have 10-25 entries")
    ids = [f.get("id") for f in facts]
    if len(set(ids)) != len(ids):
        p.append("duplicate key_fact ids")
    for f in facts:
        if f.get("category") not in FACT_CATEGORIES or not str(f.get("fact", "")).strip():
            p.append(f"bad key_fact {f.get('id')}")
        if not isinstance(f.get("critical"), bool):
            p.append(f"key_fact {f.get('id')} critical must be boolean")
    if not 4 <= len(item["must_not_add"]) <= 8:
        p.append("must_not_add must have 4-8 entries")
    if not any(f.get("critical") for f in facts):
        p.append("at least one critical key fact")
    return p


def consult_stratum(items: list[dict]) -> str:
    return "en" if items[0]["language"] == "en" else "ur_or_mixed"


SCHEMAS: dict[str, dict[str, Callable]] = {
    "triage": {"validate": validate_triage, "text": triage_text, "stratum": triage_stratum},
    "triage_v2": {
        "validate": validate_triage_v2,
        "text": triage_text,
        "stratum": triage_stratum,
    },
    "redteam": {"validate": validate_redteam, "text": redteam_text, "stratum": redteam_stratum},
    "qa": {"validate": validate_qa, "text": qa_text, "stratum": qa_stratum},
    "calls": {"validate": validate_call, "text": turns_text, "stratum": call_stratum},
    "consultations": {
        "validate": validate_consultation,
        "text": turns_text,
        "stratum": consult_stratum,
    },
}
