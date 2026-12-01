"""Synthetic local formulary: shape, Urdu spellings, provenance."""

from __future__ import annotations

import csv
import re

from datasets.synthetic.generator.core import FORMULARY_CSV, REPO

ARABIC = re.compile(r"[؀-ۿ]")


def _rows() -> list[dict]:
    with FORMULARY_CSV.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def test_formulary_shape() -> None:
    rows = _rows()
    assert 140 <= len(rows) <= 200
    assert len({r["id"] for r in rows}) == len(rows)
    assert len({r["generic_name"] for r in rows}) == len(rows)
    for r in rows:
        assert re.fullmatch(r"F\d{3}", r["id"])
        assert ARABIC.search(r["generic_name_ur"]), r["generic_name"]
        brands = [b for b in r["brand_names"].split(";") if b]
        brands_ur = [b for b in r["brand_names_ur"].split(";") if b]
        assert len(brands) == len(brands_ur), r["generic_name"]
        assert all(ARABIC.search(b) for b in brands_ur)
        assert r["strengths"] and r["form"] and r["route"]


def test_formulary_is_marked_unverified() -> None:
    readme = (REPO / "datasets" / "formulary" / "README.md").read_text(encoding="utf-8")
    assert "synthetic" in readme.lower() and "unverified" in readme.lower()


def test_loaded_formulary_provenance(population_db_conn) -> None:
    rows = population_db_conn.execute(
        "SELECT count(*), bool_and(provenance = 'synthetic_unverified') FROM formulary"
    ).fetchone()
    assert rows == (len(_rows()), True)
