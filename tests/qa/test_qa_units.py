"""Unit tests: structured lookups, streamed-marker stripping, claim splitting (Phase 11)."""

from __future__ import annotations

import datetime as dt
import uuid

from services.qa.answer import MarkerStripper, split_claims
from services.qa.records import Record
from services.qa.structured import labs_in, lookups

PID = str(uuid.uuid4())


def _res(code: str, display: str, value: float, day: str) -> Record:
    at = dt.datetime.fromisoformat(f"{day}T09:00:00+05:00")
    return Record(
        str(uuid.uuid4()),
        "results",
        PID,
        day,
        display,
        f"{display} {value}",
        data={
            "at": at,
            "code": code,
            "display": display,
            "value": value,
            "unit": "%",
            "flag": "high",
        },
    )


def test_labs_in_question() -> None:
    assert labs_in("Latest HbA1c?") == ["hba1c"]
    assert labs_in("ka last haemoglobin kitna tha") == ["hb"]
    assert labs_in("total cholesterol and LDL") == ["ldl", "chol"]
    assert labs_in("any allergies?") == []


def test_latest_trend_and_absence() -> None:
    recs = [
        _res("hba1c", "HbA1c", v, d)
        for v, d in ((9.0, "2025-01-01"), (8.0, "2025-06-01"), (7.0, "2026-01-01"))
    ]
    facts = lookups("Is the HbA1c getting better?", recs, dt.date(2026, 12, 1))
    assert "improving (falling)" in facts[0].text and len(facts[0].record_ids) == 3
    assert facts[1].text.startswith("Most recent HbA1c: 7 % on 2026-01-01")
    absent = lookups("What was the latest TSH?", recs, dt.date(2026, 12, 1))
    assert absent[0].record_ids == () and "No tsh result" in absent[0].text


def test_marker_stripper_handles_split_markers() -> None:
    s = MarkerStripper()
    out = "".join(s.feed(t) for t in ["12.5 g/dL [", "R1", "][R", "2]. Done [R3"]) + s.flush()
    assert "[" not in out and out.startswith("12.5 g/dL") and "Done" in out


def test_split_claims_keeps_markers_with_sentence() -> None:
    claims = split_claims("A 1 mg od; B 2 mg bd [R1][R2]. C on 2026-01-01 [R3]")
    assert [c.cited for c in claims] == [["R1", "R2"], ["R3"]]
    assert claims[0].text == "A 1 mg od; B 2 mg bd."
