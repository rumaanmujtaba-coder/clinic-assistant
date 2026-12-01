"""Synthetic population generator: determinism and no real-identifier patterns (rule 6)."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest

from datasets.synthetic.generator import names as N
from datasets.synthetic.generator.core import COLUMNS, Generator

# Patterns of REAL Pakistani identifiers. No generated field may match any of them.
REAL_PATTERNS = {
    "cnic": re.compile(r"(?<![0-9A-Za-z])[1-7]\d{4}-?\d{7}-?\d(?![0-9A-Za-z])"),
    # Bounded by non-alphanumerics, so hex runs inside UUIDs are not mistaken for numbers.
    "mobile": re.compile(r"(?<![0-9A-Za-z])(?:\+92|0092|0)3\d{2}[- ]?\d{7}(?![0-9A-Za-z])"),
    "landline": re.compile(r"(?<![0-9A-Za-z])(?:\+92|0092)[1-9]\d{8,9}(?![0-9A-Za-z])"),
    "email": re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),
    "street_address": re.compile(r"(?i)\b(house|plot|flat|street|st\.|road no|block [a-z]\b)"),
}


@pytest.fixture(scope="module")
def small(tmp_path_factory) -> tuple[Path, dict]:
    out = tmp_path_factory.mktemp("pop_a")
    return out, Generator("small").run(out)


def test_same_seed_same_output(small, tmp_path) -> None:
    _, manifest_a = small
    manifest_b = Generator("small").run(tmp_path)
    assert manifest_a["sha256"] == manifest_b["sha256"]
    assert manifest_a["counts"]["patients"] == 1_000
    assert manifest_a["counts"]["encounters"] == 10_000


def test_different_seed_differs(small, tmp_path) -> None:
    _, manifest_a = small
    manifest_c = Generator("small", seed=7).run(tmp_path)
    assert manifest_a["sha256"]["patients.csv"] != manifest_c["sha256"]["patients.csv"]


def test_no_field_matches_a_real_identifier_pattern(small) -> None:
    out, _ = small
    hits: list[tuple[str, str, str]] = []
    for f in sorted(out.glob("*.csv")):
        text = f.read_text(encoding="utf-8")
        for name, pattern in REAL_PATTERNS.items():
            m = pattern.search(text)
            if m:
                hits.append((f.name, name, m.group(0)))
    assert hits == []


def test_identifiers_follow_the_documented_fake_patterns(small) -> None:
    out, _ = small
    with (out / "patients.csv").open(encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    assert len({r["cnic"] for r in rows}) == len(rows)
    areas = {a for _, _, areas in N.PLACES for a in areas}
    for r in rows:
        assert re.fullmatch(r"SYN-\d{7}", r["mrn"])
        assert re.fullmatch(r"\+9200\d{8}", r["phone"])
        assert re.fullmatch(r"0\d{4}-\d{7}-\d", r["cnic"])
        assert r["synthetic"] == "t"
        assert r["area"] in areas  # city/area level only
        assert re.search(r"[؀-ۿ]", r["given_name_ur"] + r["family_name_ur"])


def test_free_text_is_marked_synthetic(small) -> None:
    out, _ = small
    with (out / "note_versions.csv").open(encoding="utf-8") as fh:
        assert all(r["body"].endswith("[synthetic record]") for r in csv.DictReader(fh))


def test_manifest_and_headers(small) -> None:
    out, manifest = small
    assert manifest["synthetic"] is True
    assert json.loads((out / "manifest.json").read_text())["seed"] == manifest["seed"]
    for table, cols in COLUMNS.items():
        with (out / f"{table}.csv").open(encoding="utf-8") as fh:
            assert tuple(next(csv.reader(fh))) == cols


@pytest.mark.parametrize(
    ("kind", "sample"),
    [
        ("cnic", "35202-1234567-1"),
        ("cnic", "3520212345671"),
        ("mobile", "+923001234567"),
        ("mobile", "0300-1234567"),
        ("landline", "+924235761234"),
        ("email", "a.b@example.com"),
        ("street_address", "House 12, Street 4"),
    ],
)
def test_real_patterns_are_detected(kind: str, sample: str) -> None:
    """Positive control: the scan above would catch real-format identifiers."""
    assert REAL_PATTERNS[kind].search(f",{sample},")
