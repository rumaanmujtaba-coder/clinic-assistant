"""Canonical formulary names for the `drug_name` slot (Phase 14, ADR 0029 §7; rule 1).

The formulary file is system data (datasets/formulary/formulary.csv, synthetic). Each row has a
generic name and brand names, Latin and Urdu script. The `drug_name` slot holds one of a row's
canonical LATIN names exactly as written here (parenthesised qualifiers removed, as the
deterministic detectors and the drug-name corrector do); its Urdu display form is the row's own
Urdu-script surface. Nothing here reads caller text.

There is no Devanagari column, so the Urdu TTS form speaks the Latin name (listening check
pending, ADR 0029 §7).
"""

from __future__ import annotations

import csv
import functools
import re
from dataclasses import dataclass
from pathlib import Path

FORMULARY_CSV = Path(__file__).resolve().parents[2] / "datasets" / "formulary" / "formulary.csv"
_PAREN = re.compile(r"\s*\([^)]*\)")


@dataclass(frozen=True)
class FormularyName:
    formulary_id: str
    latin: str  # canonical Latin name (generic or brand)
    urdu: str  # the row's Urdu-script surface for that name ("" if none)
    kind: str  # generic | brand


@functools.cache
def names_by_id(path: Path = FORMULARY_CSV) -> dict[str, tuple[FormularyName, ...]]:
    out: dict[str, tuple[FormularyName, ...]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for r in csv.DictReader(fh):
            fid = r["id"].strip()
            rows = [FormularyName(fid, _PAREN.sub("", r["generic_name"]).strip(),
                                  r["generic_name_ur"].strip(), "generic")]  # fmt: skip
            brands = [b.strip() for b in r["brand_names"].split(";") if b.strip()]
            brands_ur = [b.strip() for b in r["brand_names_ur"].split(";")]
            for i, b in enumerate(brands):
                ur = brands_ur[i] if i < len(brands_ur) else ""
                rows.append(FormularyName(fid, b, ur, "brand"))
            out[fid] = tuple(rows)
    return out


@functools.cache
def canonical_latin_names(path: Path = FORMULARY_CSV) -> frozenset[str]:
    return frozenset(n.latin for names in names_by_id(path).values() for n in names)


def lookup(formulary_id: str, latin: str) -> FormularyName | None:
    """The row's own entry for `latin` (exact, case-sensitive), or None."""
    for n in names_by_id().get(formulary_id, ()):
        if n.latin == latin:
            return n
    return None


def urdu_for(latin: str) -> str:
    for names in names_by_id().values():
        for n in names:
            if n.latin == latin and n.urdu:
                return n.urdu
    return ""
