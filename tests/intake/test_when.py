"""Deterministic date/time parser (Phase 8 item 4, ADR 0024 §5). Synthetic phrases."""

from __future__ import annotations

import datetime as dt

import pytest

from services.intake.when import parse_when

TODAY = dt.date(2026, 12, 1)  # a Tuesday


@pytest.mark.parametrize(
    ("text", "date", "time"),
    [
        # relative days, every script
        ("aaj shaam 5 baje", "2026-12-01", "17:00"),
        ("آج", "2026-12-01", None),
        ("kal subah das baje", "2026-12-02", "10:00"),
        ("کل شام سات بجے", "2026-12-02", "19:00"),
        ("कल सुबह", "2026-12-02", None),
        ("parson", "2026-12-03", None),
        ("پرسوں دوپہر ڈیڑھ بجے", "2026-12-03", "13:30"),
        ("day after tomorrow", "2026-12-03", None),
        # weekdays in every script: the next one AFTER today
        ("Friday please", "2026-12-04", None),
        ("jumme ko", "2026-12-04", None),
        ("جمعے کو گیارہ بجے", "2026-12-04", "11:00"),
        ("पीर को सुबह नौ बजे", "2026-12-07", "09:00"),
        ("mangal", "2026-12-08", None),  # today is Tuesday -> next week
        ("hafte ko", "2026-12-05", None),
        ("agle hafte", None, None),  # "next week": no date
        # day + month, numerals in every script
        ("9 December", "2026-12-09", None),
        ("نو دسمبر", "2026-12-09", None),
        ("۹ دسمبر", "2026-12-09", None),
        ("२२ दिसंबर", "2026-12-22", None),
        ("Wednesday 9 December at 9:00 am", "2026-12-09", "09:00"),
        ("the 22nd", "2026-12-22", None),
        ("5 January", "2027-01-05", None),  # passed this year -> next year
        # dates of birth are never appointment days
        ("Bais August, unnees sau nawway", None, None),
        ("Ninth of April, 2000", None, None),
        ("چھبیس جنوری، انیس سو ستانوے", None, None),
        # times
        ("saade das", None, "10:30"),
        ("ساڑھے نو", None, "09:30"),
        ("sawa gyarah baje", None, "11:15"),
        ("paune das", None, "09:45"),
        ("dhai baje", None, "14:30"),
        ("shaam 4 baje", None, "16:00"),
        ("4 baje", None, "16:00"),  # bare 1-6 = afternoon (clinic hours)
        ("5:40 pm", None, "17:40"),
        ("11:15", None, "11:15"),
        ("raat 8 baje", None, "20:00"),
        # alternatives are ambiguous: no guess
        ("Mangal ya budh, subah", None, None),
        ("10 or 11 am", None, None),
        # no date/time at all
        ("I have had pain for 2 days", None, None),
        ("", None, None),
    ],
)
def test_parse_when(text: str, date: str | None, time: str | None) -> None:
    w = parse_when(text, TODAY)
    assert (w.date.isoformat() if w.date else None) == date
    assert (f"{w.time:%H:%M}" if w.time else None) == time


def test_non_text_is_empty() -> None:
    assert parse_when(None, TODAY).date is None  # type: ignore[arg-type]


# -- when-v2: complete weekday coverage (owner follow-up 2026-12-07 item 4) ----------------------
_T2 = dt.date(2026, 12, 1)  # a Tuesday
_DAY_FORMS = {
    0: ["Monday", "mon", "peer", "pir", "somwar", "somwaar", "پیر", "سوموار", "सोमवार"],
    1: ["Tuesday", "tue", "tues", "mangal", "mangalwar", "منگل", "منگلوار", "मंगलवार"],
    2: ["Wednesday", "wed", "weds", "budh", "budhwar", "بدھ", "بدھوار", "बुधवार"],
    3: ["Thursday", "thu", "thur", "thurs", "jumerat", "jumairat", "جمعرات", "जुमेरात",
        "गुरुवार"],
    4: ["Friday", "fri", "juma", "jumma", "jumme", "jumay", "جمعہ", "جمعے", "जुमा", "शुक्रवार"],
    5: ["Saturday", "sat", "sanichar", "shaniwar", "سنیچر", "शनिवार", "ہفتے کو", "hafte ko",
        "ہفتے کے دن", "hafte ke din", "hafta wale din", "हफ़्ते को", "हफ़्ते के दिन"],
    6: ["Sunday", "sun", "itwar", "itwaar", "aitwar", "اتوار", "इतवार", "रविवार"],
}  # fmt: skip
_FRAMES = ["{d}", "{d} ko", "{d} کو", "{d} को", "{d} ke din", "{d} کے دن", "{d} के दिन",
           "on {d}", "{d} wale din"]  # fmt: skip


def _expected(wd: int) -> dt.date:
    return _T2 + dt.timedelta(days=(wd - _T2.weekday()) % 7 or 7)


@pytest.mark.parametrize("wd", range(7))
def test_every_weekday_every_script_and_frame(wd: int) -> None:
    for form in _DAY_FORMS[wd]:
        frames = ["{d}"] if " " in form else _FRAMES
        for f in frames:
            text = f.format(d=form)
            assert parse_when(text, _T2).date == _expected(wd), text


@pytest.mark.parametrize(
    "text",
    ["agle hafte", "is hafte", "ek hafte se", "2 hafte se", "اگلے ہفتے", "اس ہفتے",
     "میرے پیر میں درد", "pir mein dard", "peer par chot"],
)  # fmt: skip
def test_week_and_foot_are_not_days(text: str) -> None:
    assert parse_when(text, _T2).date is None
