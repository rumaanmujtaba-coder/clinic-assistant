"""Clinical content for the synthetic population: complaints, prescriptions, lab panels.

Everything here is invented, simplified and NOT clinical guidance. Notes and prescriptions are
plausible-looking records for testing data access, never advice, and never patient-facing
(CLAUDE.md rule 1). Reference ranges are typical adult textbook ranges, simplified.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# (generic name in datasets/formulary/formulary.csv, frequency, days; 0 days = long-term)
Rx = tuple[str, str, int]


@dataclass(frozen=True)
class Complaint:
    code: str
    texts: tuple[str, ...]
    weight: int
    assessment: str
    plan: str
    meds: tuple[Rx, ...] = ()
    max_meds: int = 2
    labs: tuple[tuple[str, float], ...] = ()  # (panel code, probability)
    referral: tuple[str, float] | None = None  # (specialty, probability)
    follow_up: tuple[str, float, tuple[int, ...]] = ("review", 0.08, (14, 28))
    chronic: str | None = None  # patient profile this review belongs to


ACUTE: tuple[Complaint, ...] = (
    Complaint(
        "fever",
        ("Fever for 2 days", "Fever and body aches for 3 days", "Low-grade fever since yesterday"),
        14,
        "Likely viral febrile illness.",
        "Fluids, rest, review if not settling.",
        (("paracetamol", "tds", 3),),
        1,
        (("cbc", 0.35), ("lft", 0.05)),
    ),
    Complaint(
        "cough",
        ("Cough for 1 week", "Dry cough and sore throat", "Productive cough for 5 days"),
        12,
        "Upper respiratory tract infection.",
        "Symptomatic care; safety-net advice given.",
        (
            ("ambroxol", "tds", 5),
            ("dextromethorphan", "tds", 5),
            ("cetirizine", "od", 5),
            ("azithromycin", "od", 3),
        ),
        2,
        (("cbc", 0.1),),
    ),
    Complaint(
        "sore_throat",
        ("Sore throat for 3 days", "Painful swallowing since 2 days"),
        8,
        "Pharyngitis.",
        "Analgesia, warm fluids.",
        (("paracetamol", "tds", 3), ("amoxicillin", "tds", 5)),
        2,
    ),
    Complaint(
        "abdominal_pain",
        ("Upper abdominal pain after meals", "Crampy abdominal pain"),
        7,
        "Dyspepsia, no alarm features recorded.",
        "Acid suppression trial.",
        (("omeprazole", "od", 14), ("hyoscine butylbromide", "tds", 3)),
        2,
        (("cbc", 0.2), ("lft", 0.15)),
    ),
    Complaint(
        "diarrhoea",
        ("Loose stools for 2 days", "Diarrhoea and mild cramps"),
        6,
        "Acute gastroenteritis, mild.",
        "Oral rehydration; hygiene advice.",
        (
            ("oral rehydration salts", "prn", 3),
            ("zinc sulfate", "od", 10),
            ("metronidazole", "tds", 5),
        ),
        2,
    ),
    Complaint(
        "vomiting",
        ("Nausea and vomiting since morning",),
        3,
        "Gastritis, tolerating fluids.",
        "Antiemetic and fluids.",
        (("domperidone", "tds", 3), ("oral rehydration salts", "prn", 3)),
        2,
    ),
    Complaint(
        "heartburn",
        ("Burning chest discomfort after meals",),
        4,
        "Reflux symptoms.",
        "Lifestyle advice and PPI.",
        (("esomeprazole", "od", 28), ("famotidine", "bd", 14)),
        1,
    ),
    Complaint(
        "headache",
        ("Headache for 2 days", "Recurrent tension-type headaches"),
        6,
        "Tension-type headache.",
        "Simple analgesia, sleep hygiene.",
        (("paracetamol", "tds", 3), ("ibuprofen", "tds", 3)),
        1,
    ),
    Complaint(
        "back_pain",
        ("Lower back pain after lifting", "Back pain for 1 week"),
        6,
        "Mechanical low back pain.",
        "Analgesia, stay active, physiotherapy advice.",
        (("diclofenac sodium", "bd", 5), ("tizanidine", "hs", 5)),
        2,
        referral=("orthopaedics", 0.03),
    ),
    Complaint(
        "joint_pain",
        ("Knee pain on walking", "Pain in both knees"),
        5,
        "Probable osteoarthritis.",
        "Analgesia, weight and exercise advice.",
        (("paracetamol", "tds", 14), ("naproxen", "bd", 7)),
        1,
        (("cbc", 0.1),),
        ("orthopaedics", 0.05),
    ),
    Complaint(
        "rash",
        ("Itchy rash on arms", "Skin rash for 4 days"),
        4,
        "Eczematous rash.",
        "Emollients, topical steroid short course.",
        (("betamethasone valerate", "bd", 7), ("levocetirizine", "od", 7)),
        2,
        referral=("dermatology", 0.05),
    ),
    Complaint(
        "urinary_symptoms",
        ("Burning on passing urine", "Frequency and dysuria"),
        5,
        "Uncomplicated lower urinary tract infection.",
        "Antibiotic course, fluids.",
        (("nitrofurantoin", "bd", 5), ("fosfomycin", "stat", 1)),
        1,
        (("renal", 0.1),),
    ),
    Complaint(
        "dizziness",
        ("Dizziness on standing", "Spinning sensation since yesterday"),
        3,
        "Benign positional vertigo, probable.",
        "Vestibular advice, short course.",
        (("betahistine", "tds", 7), ("cinnarizine", "tds", 5)),
        1,
        (("cbc", 0.2),),
        ("ent", 0.04),
    ),
    Complaint(
        "fatigue",
        ("Tiredness for several weeks",),
        4,
        "Fatigue, cause unclear.",
        "Bloods requested.",
        (("ferrous sulfate", "od", 30), ("folic acid", "od", 30)),
        1,
        (("cbc", 0.8), ("thyroid", 0.5), ("renal", 0.2)),
    ),
    Complaint(
        "ear_pain",
        ("Ear pain for 2 days",),
        3,
        "Otitis externa/media, mild.",
        "Analgesia, review if discharge.",
        (("paracetamol", "tds", 3), ("co-amoxiclav", "bd", 5)),
        2,
        referral=("ent", 0.03),
    ),
    Complaint(
        "anxiety",
        ("Feeling anxious and poor sleep",),
        3,
        "Anxiety symptoms.",
        "Talking therapy information; review.",
        (("escitalopram", "od", 28),),
        1,
        referral=("psychiatry", 0.1),
        follow_up=("review", 0.4, (28,)),
    ),
    Complaint(
        "chest_pain",
        ("Chest tightness on exertion",),
        1,
        "Chest pain, needs cardiac assessment.",
        "ECG arranged; urgent referral.",
        (("aspirin (low dose)", "od", 0),),
        1,
        (("lipid", 0.6), ("cbc", 0.3)),
        ("cardiology", 0.7),
        ("call", 0.5, (7,)),
    ),
    Complaint(
        "shortness_of_breath",
        ("Breathless on climbing stairs",),
        1,
        "Breathlessness, assessment ongoing.",
        "Bloods and chest review.",
        (("salbutamol", "prn", 0),),
        1,
        (("cbc", 0.5),),
        ("internal_medicine", 0.3),
        ("review", 0.5, (7, 14)),
    ),
)

CHRONIC: tuple[Complaint, ...] = (
    Complaint(
        "diabetes_review",
        ("Diabetes review", "Routine diabetes follow-up"),
        0,
        "Type 2 diabetes, on treatment.",
        "Continue medication; diet and activity advice.",
        (
            ("metformin", "bd", 0),
            ("glimepiride", "od", 0),
            ("sitagliptin", "od", 0),
            ("vildagliptin-metformin", "bd", 0),
            ("empagliflozin", "od", 0),
        ),
        2,
        (("diabetes", 0.65), ("renal", 0.25), ("lipid", 0.25)),
        ("endocrinology", 0.02),
        ("review", 0.55, (84, 90)),
        chronic="diabetes",
    ),
    Complaint(
        "hypertension_review",
        ("Blood pressure review",),
        0,
        "Essential hypertension.",
        "Continue treatment; salt reduction advice.",
        (
            ("amlodipine", "od", 0),
            ("losartan", "od", 0),
            ("bisoprolol", "od", 0),
            ("hydrochlorothiazide", "od", 0),
            ("atorvastatin", "od", 0),
        ),
        2,
        (("renal", 0.3), ("lipid", 0.25)),
        ("cardiology", 0.02),
        ("review", 0.45, (56, 84)),
        chronic="hypertension",
    ),
    Complaint(
        "asthma_review",
        ("Asthma review",),
        0,
        "Asthma, partly controlled.",
        "Inhaler technique checked.",
        (("salbutamol", "prn", 0), ("budesonide-formoterol", "bd", 0), ("montelukast", "od", 0)),
        2,
        (),
        None,
        ("review", 0.35, (56, 84)),
        chronic="asthma",
    ),
    Complaint(
        "thyroid_review",
        ("Thyroid review",),
        0,
        "Hypothyroidism on replacement.",
        "Continue levothyroxine; recheck TFTs.",
        (("levothyroxine", "od", 0),),
        1,
        (("thyroid", 0.75),),
        None,
        ("test", 0.5, (42, 84)),
        chronic="hypothyroidism",
    ),
)

# Chronic profiles: (name, prevalence)
PROFILES: tuple[tuple[str, float], ...] = (
    ("diabetes", 0.14),
    ("hypertension", 0.20),
    ("asthma", 0.06),
    ("hypothyroidism", 0.04),
)


@dataclass(frozen=True)
class Analyte:
    code: str
    display: str
    unit: str
    low: float | None
    high: float | None
    mean: float
    sd: float
    decimals: int = 1
    critical: tuple[float | None, float | None] = (None, None)


@dataclass(frozen=True)
class Panel:
    code: str
    display: str
    analytes: tuple[Analyte, ...] = field(default_factory=tuple)


PANELS: dict[str, Panel] = {
    p.code: p
    for p in (
        Panel(
            "cbc",
            "Complete blood count",
            (
                Analyte("hb", "Haemoglobin", "g/dL", 12.0, 16.5, 13.2, 1.6, 1, (7.0, None)),
                Analyte("wbc", "White cell count", "10^9/L", 4.0, 11.0, 7.5, 2.4, 1, (2.0, 30.0)),
                Analyte("plt", "Platelets", "10^9/L", 150, 400, 260, 70, 0, (50, None)),
            ),
        ),
        Panel(
            "diabetes",
            "Diabetes panel",
            (
                Analyte("hba1c", "HbA1c", "%", 4.0, 5.6, 7.4, 1.0, 1),
                Analyte("fbg", "Fasting glucose", "mg/dL", 70, 99, 140, 35, 0, (50, 400)),
            ),
        ),
        Panel(
            "lipid",
            "Lipid profile",
            (
                Analyte("chol", "Total cholesterol", "mg/dL", None, 200, 190, 35, 0),
                Analyte("ldl", "LDL cholesterol", "mg/dL", None, 100, 115, 30, 0),
                Analyte("hdl", "HDL cholesterol", "mg/dL", 40, None, 45, 10, 0),
                Analyte("tg", "Triglycerides", "mg/dL", None, 150, 160, 55, 0),
            ),
        ),
        Panel(
            "renal",
            "Renal function",
            (
                Analyte("creat", "Creatinine", "mg/dL", 0.6, 1.2, 0.95, 0.25, 2, (None, 4.0)),
                Analyte("urea", "Urea", "mg/dL", 15, 45, 30, 9, 0),
                Analyte("na", "Sodium", "mmol/L", 135, 145, 139, 3, 0, (120, 160)),
                Analyte("k", "Potassium", "mmol/L", 3.5, 5.1, 4.3, 0.45, 1, (2.8, 6.0)),
            ),
        ),
        Panel(
            "lft",
            "Liver function",
            (
                Analyte("alt", "ALT", "U/L", 7, 56, 32, 14, 0),
                Analyte("bili", "Total bilirubin", "mg/dL", 0.1, 1.2, 0.7, 0.3, 1),
            ),
        ),
        Panel(
            "thyroid",
            "Thyroid function",
            (
                Analyte("tsh", "TSH", "mIU/L", 0.4, 4.0, 2.4, 1.5, 2),
                Analyte("ft4", "Free T4", "ng/dL", 0.8, 1.8, 1.2, 0.25, 2),
            ),
        ),
    )
}

REFERRAL_REASONS: dict[str, str] = {
    "cardiology": "Exertional chest symptoms; please assess.",
    "orthopaedics": "Persistent musculoskeletal pain despite conservative care.",
    "dermatology": "Rash not settling with first-line treatment.",
    "ent": "Recurrent ear or balance symptoms.",
    "psychiatry": "Anxiety symptoms; specialist assessment requested.",
    "internal_medicine": "Breathlessness under investigation.",
    "endocrinology": "Glycaemic control above target on current treatment.",
}
