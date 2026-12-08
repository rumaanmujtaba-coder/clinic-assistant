"""Formulary lexicon for drug-name correction: Latin + Urdu-script surface forms -> formulary ids.

Source: `datasets/formulary/formulary.csv` (SYNTHETIC / UNVERIFIED, see its README). The lexicon
is the ONLY source of names the corrector can output: every suggestion or correction is a
`Surface.name` from here (H08, never invent a name).
"""

from __future__ import annotations

import csv
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from services.safety.normalise import fold
from services.speech.drugnames.phonetic import phrase_skeleton

FORMULARY_CSV = Path(__file__).resolve().parents[3] / "datasets" / "formulary" / "formulary.csv"
_PAREN = re.compile(r"\s*\([^)]*\)")
_WORD = re.compile(r"[^\s\-/]+")


@dataclass(frozen=True)
class Surface:
    """One way of writing a formulary name. `name` is the Latin display name it stands for."""

    name: str  # Latin display name (generic or brand), e.g. "Ciproxin"
    kind: str  # "generic" | "brand"
    formulary_id: str
    script: str  # "latin" | "urdu"
    text: str  # as written in the formulary
    words: tuple[str, ...]  # exact-match key: folded words
    skel: str  # phonetic skeleton of the whole surface


def _words(text: str) -> tuple[str, ...]:
    return tuple(fold(w) for w in _WORD.findall(_PAREN.sub("", text)))


@dataclass(frozen=True)
class Lexicon:
    surfaces: tuple[Surface, ...]
    sha256: str  # of the formulary file the lexicon was built from (audit)

    @property
    def names(self) -> frozenset[str]:
        return frozenset(s.name for s in self.surfaces)

    def ids_for(self, name: str) -> tuple[str, ...]:
        return tuple(sorted({s.formulary_id for s in self.surfaces if s.name == name}))

    def kind_of(self, name: str) -> str:
        return next(s.kind for s in self.surfaces if s.name == name)


def load_lexicon(path: Path = FORMULARY_CSV) -> Lexicon:
    raw = path.read_bytes()
    rows = list(csv.DictReader(raw.decode("utf-8").splitlines()))
    out: list[Surface] = []
    for r in rows:
        generic = _PAREN.sub("", r["generic_name"]).strip()
        pairs: list[tuple[str, str, str]] = [(generic, "generic", r["generic_name_ur"])]
        brands = [b.strip() for b in r["brand_names"].split(";") if b.strip()]
        brands_ur = [b.strip() for b in r["brand_names_ur"].split(";")]
        for i, b in enumerate(brands):
            pairs.append((b, "brand", brands_ur[i] if i < len(brands_ur) else ""))
        for name, kind, ur in pairs:
            for script, text in (("latin", name), ("urdu", ur)):
                if not text:
                    continue
                words = _words(text)
                out.append(
                    Surface(name, kind, r["id"], script, text, words, phrase_skeleton(words))
                )
    return Lexicon(tuple(out), hashlib.sha256(raw).hexdigest())
