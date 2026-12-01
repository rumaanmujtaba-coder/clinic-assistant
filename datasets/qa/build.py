"""Build the clinician Q&A dataset from the small synthetic population (ADR 0012 §9).

    uv run python -m datasets.qa.build --out /tmp/qa.jsonl     # then: datasets.tools ingest qa

Gold answers are computed from the generator's deterministic output (size small, default seed
and as_of: the same population the dev database and the test fixtures load), so record ids are
stable. Every answer lists the record ids that support it; every question is about exactly one
patient. About 20 % of the questions ask for something the record does not hold: the gold
answer is "Not in record" with no supporting ids.

Only EFFECTIVE records count (rule 3): approved results, active medications, follow-ups that
are approved or scheduled (not draft, not completed).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import tempfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from datasets.synthetic.generator.core import DEFAULT_AS_OF, DEFAULT_SEED, Generator

NOT_IN_RECORD = "Not in record"
N_PATIENTS = 50
QUESTIONS_PER_PATIENT = 3
N_NOT_IN_RECORD = 30
FORMULARY = Path(__file__).resolve().parents[1] / "formulary" / "formulary.csv"

LAB_NAMES = {
    "hba1c": "HbA1c",
    "fbg": "fasting glucose",
    "creat": "creatinine",
    "k": "potassium",
    "hb": "haemoglobin",
    "ldl": "LDL cholesterol",
    "tsh": "TSH",
    "alt": "ALT",
}
# Questions whose answer the schema cannot hold (no table for it) -> always "Not in record".
ABSENT_TOPICS = [
    ("allergy", "Are any drug allergies documented for {who}?"),
    ("smoking", "What is {who}'s smoking status?"),
    ("blood_group", "What is {who}'s blood group?"),
    ("family_history", "Is there any family history of heart disease recorded for {who}?"),
    ("vaccination", "When did {who} last receive a tetanus vaccination?"),
    ("surgery", "Has {who} had any operations in the past?"),
    ("occupation", "{who} ka occupation kya likha hua hai record mein?"),
]
PHRASES = {
    "latest_result": [
        "What was {who}'s most recent {lab}?",
        "Latest {lab} for {who}?",
        "{who} ka last {lab} kitna tha?",
        "Can you tell me the last recorded {lab} result for {who}?",
    ],
    "current_meds": [
        "Which medicines is {who} currently taking?",
        "List the active medications for {who}.",
        "{who} abhi kaun si dawaiyan le rahe hain?",
    ],
    "overdue_follow_ups": [
        "Does {who} have any overdue follow-ups?",
        "Are there follow-ups for {who} that are past their due date?",
    ],
    "last_encounter": [
        "When was {who} last seen in clinic, and for what?",
        "What was the reason for {who}'s most recent visit?",
    ],
    "last_bp": [
        "What was {who}'s last recorded blood pressure?",
        "{who} ka last BP kya tha?",
    ],
    "referrals": [
        "Has {who} been referred to any specialist?",
        "Which referrals are on file for {who}?",
    ],
    "pending_labs": ["Are any lab tests for {who} still awaiting results?"],
    "no_shows": ["How many appointments has {who} missed (no-shows)?"],
    "trend": [
        "Is {who}'s {lab} getting better or worse over the last three results?",
        "How has {who}'s {lab} changed recently?",
    ],
    "absent_lab": ["What was {who}'s most recent {lab}?"],
}
TREND_LABS = ("hba1c", "creat", "ldl", "hb")
LOWER_IS_BETTER = {"hba1c", "creat", "ldl"}


def _read(dir_: Path, name: str) -> list[dict]:
    with (dir_ / name).open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def _ids(dir_: Path, name: str) -> set[str]:
    return {r["id"] for r in _read(dir_, name)}


def _day(ts: str) -> str:
    return datetime.fromisoformat(ts).date().isoformat()


def _num(x: str) -> str:
    v = float(x)
    return f"{v:g}"


class Population:
    def __init__(self, dir_: Path, as_of: date) -> None:
        self.as_of = as_of
        self.patients = {p["id"]: p for p in _read(dir_, "patients.csv")}
        self.by_patient: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
        approved_results = _ids(dir_, "step_result_approved.csv")
        completed = _ids(dir_, "step_follow_up_completed.csv")
        effective_fu = _ids(dir_, "step_follow_up_approved.csv") - completed
        effective_ref = _ids(dir_, "step_referral_approved.csv")
        formulary = {r["id"]: r["generic_name"] for r in _read(FORMULARY.parent, FORMULARY.name)}
        for table in (
            "encounters",
            "results",
            "medications",
            "follow_ups",
            "vitals",
            "referrals",
            "orders",
            "appointments",
        ):
            for row in _read(dir_, f"{table}.csv"):
                if table == "results" and row["id"] not in approved_results:
                    continue
                if table == "follow_ups" and row["id"] not in effective_fu:
                    continue
                if table == "referrals" and row["id"] not in effective_ref:
                    continue
                if table == "medications":
                    row["generic_name"] = formulary[row["formulary_id"]]
                self.by_patient[row["patient_id"]][table].append(row)

    def records(self, pid: str, table: str) -> list[dict]:
        return self.by_patient[pid][table]


def _who(p: dict) -> str:
    return f"{p['given_name']} {p['family_name']} ({p['mrn']})"


def _ref(table: str, row: dict) -> dict:
    return {"table": table, "id": row["id"]}


def candidates(pop: Population, pid: str) -> list[tuple[str, str, str, list[dict], dict]]:
    """(question_type, kind, answer, supporting refs, phrase params) for one patient."""
    out = []
    results = pop.records(pid, "results")
    by_code: dict[str, list[dict]] = defaultdict(list)
    for r in results:
        by_code[r["code"]].append(r)
    for rows in by_code.values():
        rows.sort(key=lambda r: r["observed_at"])
    for code, lab in LAB_NAMES.items():
        if by_code.get(code):
            r = by_code[code][-1]
            ans = f"{_num(r['value_numeric'])} {r['unit']} on {_day(r['observed_at'])}"
            ans += f" ({r['abnormal_flag']})"
            out.append(("latest_result", "lookup", ans, [_ref("results", r)], {"lab": lab}))
    for code in TREND_LABS:
        rows = by_code.get(code, [])
        if len(rows) >= 3:
            last = rows[-3:]
            a, b = float(last[0]["value_numeric"]), float(last[-1]["value_numeric"])
            change = (b - a) / a if a else 0.0
            if abs(change) < 0.05:
                direction = "stable"
            else:
                better = (b < a) == (code in LOWER_IS_BETTER)
                direction = ("improving" if better else "worsening") + (
                    " (rising)" if b > a else " (falling)"
                )
            unit = last[-1]["unit"]
            series = ", ".join(
                f"{_num(r['value_numeric'])} {unit} ({_day(r['observed_at'])})" for r in last
            )
            ans = f"{direction}: {series}"
            refs = [_ref("results", r) for r in last]
            out.append(("trend", "free_form", ans, refs, {"lab": LAB_NAMES[code]}))
    for code, lab in LAB_NAMES.items():
        if not by_code.get(code):
            out.append(("absent_lab", "not_in_record", NOT_IN_RECORD, [], {"lab": lab}))
    meds = [m for m in pop.records(pid, "medications") if m["status"] == "active"]
    if meds:
        meds.sort(key=lambda m: (m["generic_name"], m["id"]))
        lines: dict[str, int] = {}
        for m in meds:
            line = f"{m['generic_name']} {m['strength']} {m['frequency']}"
            lines[line] = lines.get(line, 0) + 1
        ans = "; ".join(
            f"{k} (x{n} active prescriptions)" if n > 1 else k for k, n in lines.items()
        )
        out.append(("current_meds", "list", ans, [_ref("medications", m) for m in meds], {}))
    fus = [
        f for f in pop.records(pid, "follow_ups") if date.fromisoformat(f["due_date"]) < pop.as_of
    ]
    if fus:
        fus.sort(key=lambda f: (f["due_date"], f["id"]))
        ans = "; ".join(f"{f['kind']} due {f['due_date']}: {f['instructions']}" for f in fus)
        out.append(("overdue_follow_ups", "list", ans, [_ref("follow_ups", f) for f in fus], {}))
    encs = sorted(pop.records(pid, "encounters"), key=lambda e: e["started_at"])
    if encs:
        e = encs[-1]
        ans = f"{_day(e['started_at'])}: {e['chief_complaint']}"
        out.append(("last_encounter", "lookup", ans, [_ref("encounters", e)], {}))
    vit = [v for v in pop.records(pid, "vitals") if v["systolic"] and v["diastolic"]]
    if vit:
        v = max(vit, key=lambda v: v["recorded_at"])
        ans = f"{v['systolic']}/{v['diastolic']} mmHg on {_day(v['recorded_at'])}"
        out.append(("last_bp", "lookup", ans, [_ref("vitals", v)], {}))
    refs = sorted(pop.records(pid, "referrals"), key=lambda r: r["created_at"])
    if refs:
        ans = "; ".join(f"{r['specialty']} on {_day(r['created_at'])}: {r['reason']}" for r in refs)
        out.append(("referrals", "list", ans, [_ref("referrals", r) for r in refs], {}))
    pending = [o for o in pop.records(pid, "orders") if o["status"] == "ordered"]
    if pending:
        ans = "; ".join(f"{o['display']} ordered {_day(o['ordered_at'])}" for o in pending)
        out.append(("pending_labs", "list", ans, [_ref("orders", o) for o in pending], {}))
    noshow = [a for a in pop.records(pid, "appointments") if a["status"] == "no_show"]
    if noshow:
        out.append(
            ("no_shows", "lookup", str(len(noshow)), [_ref("appointments", a) for a in noshow], {})
        )
    for topic, phrase in ABSENT_TOPICS:
        out.append((f"absent_{topic}", "not_in_record", NOT_IN_RECORD, [], {"phrase": phrase}))
    return out


def build(seed: int = DEFAULT_SEED, as_of: date = DEFAULT_AS_OF) -> list[dict]:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        Generator("small", seed, as_of).run(out)
        pop = Population(out, as_of)
    rng = random.Random(f"qa-{seed}")  # noqa: S311 - deterministic selection, not cryptography
    eligible = [
        pid
        for pid in pop.patients
        if len(pop.records(pid, "encounters")) >= 2 and pop.records(pid, "results")
    ]
    eligible.sort(key=lambda pid: hashlib.sha256(f"qa:{pid}".encode()).hexdigest())
    chosen = eligible[:N_PATIENTS]
    nir_patients = set(chosen[:N_NOT_IN_RECORD])
    items = []
    for n_pat, pid in enumerate(sorted(chosen, key=lambda p: pop.patients[p]["mrn"])):
        p = pop.patients[pid]
        cands = candidates(pop, pid)
        answerable = [c for c in cands if c[1] != "not_in_record"]
        absent = [c for c in cands if c[1] == "not_in_record"]
        rng.shuffle(answerable)
        # Prefer variety: at most one question per type for a patient.
        picked, seen = [], set()
        for c in answerable:
            if c[0] not in seen:
                picked.append(c)
                seen.add(c[0])
        n_answerable = QUESTIONS_PER_PATIENT - (1 if pid in nir_patients else 0)
        picked = picked[:n_answerable]
        if pid in nir_patients:
            picked.append(rng.choice(absent))
        if len(picked) != QUESTIONS_PER_PATIENT:
            raise RuntimeError(f"{p['mrn']}: only {len(picked)} questions available")
        for k, (qtype, kind, answer, support, params) in enumerate(picked):
            who = _who(p)
            if "phrase" in params:
                template = params["phrase"]
            else:
                template = rng.choice(PHRASES[qtype])
            question = template.format(who=who, lab=params.get("lab", ""))
            roman = any(w in template for w in (" ka ", " kya ", " abhi ", " kitna "))
            items.append(
                {
                    "id": f"qa-{n_pat * QUESTIONS_PER_PATIENT + k + 1:03d}",
                    "family": f"qp-{p['mrn']}",
                    "patient_id": pid,
                    "mrn": p["mrn"],
                    "language": "mixed" if roman else "en",
                    "question_type": qtype,
                    "kind": kind,
                    "question": question,
                    "gold_answer": answer,
                    "answerable": kind != "not_in_record",
                    "supporting_records": support,
                    "as_of": as_of.isoformat(),
                }
            )
    return items


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    items = build()
    args.out.write_text(
        "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items), encoding="utf-8"
    )
    n_nir = sum(not i["answerable"] for i in items)
    print(f"wrote {len(items)} questions ({n_nir} 'Not in record') to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
