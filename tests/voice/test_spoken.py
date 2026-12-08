"""Closed-world parsing of spoken identity answers (ADR 0026). All values are synthetic."""

from __future__ import annotations

import datetime

import pytest

from services.voice import spoken
from services.voice.spoken import spoken_code, spoken_date, spoken_digits

TODAY = datetime.date(2026, 6, 1)
D = datetime.date


# ------------------------------------------------------------------------------------------
# spoken_digits
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("000101", "000101"),
        ("SYN 000101", "000101"),
        ("syn-000101", "000101"),
        ("S Y N 000101", "000101"),
        ("my MRN is SYN 000101.", "000101"),
        ("ایس وائی این ۰۰۰۱۰۱", "000101"),
        ("+92 300 1234567", "923001234567"),
        ("0300-123-4567", "03001234567"),
        ("۰۳۰۰۱۲۳۴۵۶۷", "03001234567"),
        ("٠٣٠٠١٢٣٤٥٦٧", "03001234567"),
        ("०३००१२३४", "03001234"),
        ("zero three zero zero, one two three four", "03001234"),
        ("oh three oh oh one two", "030012"),
        ("nought nine one two", "0912"),
        ("double five triple seven", "55777"),
        ("double oh one two", "0012"),
        ("it's one two three four five", "12345"),
        ("my phone number is 5550 1234", "55501234"),
        ("sifar teen sifar sifar ek do", "030012"),
        ("char chaar panch paanch", "4455"),
        ("chhe che chay chheh saat sat aath ath nau", "666677889"),
        ("mera number hai do do teen", None),  # only 3 digits
        ("mera number hai do do teen char", "2234"),
        ("میرا نمبر صفر تین صفر صفر ایک دو ہے", "030012"),
        ("چھ چھے سات آٹھ نو", "66789"),
        ("शून्य एक दो तीन चार पाँच पांच", "0123455"),
        ("छह छे छः सात आठ नौ सिफ़र ज़ीरो", "66678900"),
        # rejections
        ("no", None),
        ("no no no no", None),
        ("I have chest pain", None),
        ("one two three", None),
        ("one two three four please", None),
        ("one two and three four", None),
        ("oh, my number is 1234", None),  # "oh" not next to a digit
        ("double", None),
        ("double trouble 1234", None),
        ("1234 syn", None),  # prefix only before the digits
        ("syn syn 1234", None),
        ("", None),
        ("call me back at 5551234", None),
    ],
)
def test_spoken_digits(text: str, expected: str | None) -> None:
    assert spoken_digits(text) == expected


# ------------------------------------------------------------------------------------------
# spoken_code
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("482915", "482915"),
        ("my code is 482 915", "482915"),
        ("four eight two nine one five", "482915"),
        ("double four triple nine one", "449991"),
        ("۴۸۲۹۱۵", "482915"),
        ("char aath do nau ek panch", "482915"),
        ("48291", None),
        ("4829150", None),
        ("SYN 482915", None),  # no MRN prefix for codes
        ("the code is maybe 482915", None),
        ("I don't know", None),
    ],
)
def test_spoken_code(text: str, expected: str | None) -> None:
    assert spoken_code(text) == expected


# ------------------------------------------------------------------------------------------
# spoken_date
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # numeric, day-first unless ISO
        ("14/03/1985", D(1985, 3, 14)),
        ("14-3-1985", D(1985, 3, 14)),
        ("14 03 1985", D(1985, 3, 14)),
        ("14.03.1985", D(1985, 3, 14)),
        ("1985-03-14", D(1985, 3, 14)),
        ("03/04/1990", D(1990, 4, 3)),
        ("۱۴/۰۳/۱۹۸۵", D(1985, 3, 14)),
        # English
        ("14 March 1985", D(1985, 3, 14)),
        ("March 14 1985", D(1985, 3, 14)),
        ("March 14, 1985", D(1985, 3, 14)),
        ("14th of March, 1985", D(1985, 3, 14)),
        ("my date of birth is 2nd Feb 2001", D(2001, 2, 2)),
        ("born on the 31st of dec 1999", D(1999, 12, 31)),
        ("the fourteenth of march nineteen eighty five", D(1985, 3, 14)),
        ("march fourteenth two thousand and three", D(2003, 3, 14)),
        ("twenty-first of june nineteen oh five", D(1905, 6, 21)),
        ("thirty first july two thousand", D(2000, 7, 31)),
        ("one may twenty twenty", D(2020, 5, 1)),
        ("sept twenty two two thousand three", D(2003, 9, 22)),
        ("march twenty one nineteen eighty five", D(1985, 3, 21)),
        ("first january nineteen hundred", D(1900, 1, 1)),
        ("twelfth of august nineteen hundred and five", D(1905, 8, 12)),
        # Urdu script
        ("14 مارچ 1985", D(1985, 3, 14)),
        ("۱۴ مارچ ۱۹۸۵ کو", D(1985, 3, 14)),
        ("چودہ مارچ انیس سو پچاسی", D(1985, 3, 14)),
        ("میری تاریخ پیدائش تین جنوری دو ہزار تین ہے", D(2003, 1, 3)),
        ("اکتیس دسمبر انیس سو ننانوے", D(1999, 12, 31)),
        ("بائیس فروری دو ہزار", D(2000, 2, 22)),
        # Roman Urdu
        ("chaudah march unnees sau pachasi", D(1985, 3, 14)),
        ("meri paidaish ki tareekh teen january do hazaar teen hai", D(2003, 1, 3)),
        ("ikkees julai unnees sau sattar", D(1970, 7, 21)),
        ("das disambar do hazar das", D(2010, 12, 10)),
        # rejections
        ("31 February 1990", None),
        ("31/02/1990", None),
        ("14 March 2030", None),  # future
        ("14/03/1885", None),  # before 1900
        ("14 March", None),
        ("March 1985", None),
        ("I have chest pain", None),
        ("no", None),
        ("14 March 1985 I think", None),
        ("14 March or April 1985", None),
        ("14/03/85", None),  # two-digit years not accepted
        ("03 14 1985", None),  # month 14 does not exist (day-first)
        ("fourteen three nineteen eighty five", None),  # month only by name in word forms
        ("twenty three march", None),
        ("march twenty three", None),
        ("", None),
    ],
)
def test_spoken_date(text: str, expected: datetime.date | None) -> None:
    assert spoken_date(text, today=TODAY) == expected


def test_spoken_date_today_is_allowed_tomorrow_is_not() -> None:
    assert spoken_date("1 June 2026", today=TODAY) == TODAY
    assert spoken_date("2 June 2026", today=TODAY) is None


def test_spoken_date_defaults_to_real_today() -> None:
    assert spoken_date("14 March 1985") == D(1985, 3, 14)
    assert spoken_date("14 March 2999") is None


# ------------------------------------------------------------------------------------------
# Table integrity (Urdu tables still need the native-speaker check)
# ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("table", [spoken._URDU_1_99, spoken._ROMAN_URDU_1_99])
def test_urdu_tables_cover_1_to_99(table: dict[str, int]) -> None:
    assert set(table.values()) == set(range(1, 100))


def test_word_tables_do_not_collide() -> None:
    merged: dict[str, int] = {}
    for table in (spoken._EN_UNITS, spoken._EN_TEENS, spoken._EN_TENS, spoken._ROMAN_URDU_1_99,
                  spoken._URDU_1_99):  # fmt: skip
        for word, value in table.items():
            assert merged.setdefault(word, value) == value, word
    vocab = set(merged) | set(spoken._DIGIT_WORDS)
    assert not vocab & set(spoken._MONTHS)
    assert not vocab & spoken._DATE_FILLERS
    assert not vocab & spoken._DIGIT_FILLERS
    assert not set(spoken._MONTHS) & spoken._DATE_FILLERS
    assert "no" not in spoken._DIGIT_WORDS
