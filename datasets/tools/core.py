"""Shared dataset tooling: cards, manifests, family-level splits, frozen test splits, leakage.

Layout of a dataset folder (ADR 0012):

    datasets/<name>/
      card.yaml              purpose, provenance, review fields (ADR 0005), split rule, frozen block
      splits/{train,dev,test}.jsonl   canonical items, one JSON object per line, sorted by id
      manifest.json          one record per item: id, family, split, path, sha256, review fields
      frozen/test.sha256     sha256sum-format checksum of splits/test.jsonl once frozen

Rules enforced here:
- Splits are assigned per **scenario family**, never per item; a family never crosses splits.
- Assignment is deterministic and stratified (hash of salt + family id, proportional per stratum).
- A frozen test split never changes. New families after freezing go to train/dev only.
- Leakage = shared family, exact duplicate (normalised sha256) or near-duplicate (character
  5-gram overlap) between different splits, inside one dataset or across datasets.
"""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from datasets.tools import textnorm
from datasets.tools.schemas import SCHEMAS, synthetic_problems

DATASETS_DIR = Path(__file__).resolve().parents[1]
SPLITS = ("train", "dev", "test")
REVIEW_FIELDS = ("reviewed_by", "reviewer_role", "review_date")
# Decision and comment of the review (datasets/tools/review.py); empty until reviewed.
REVIEW_EXTRA = ("review_decision", "review_comment")
REVIEW_DECISIONS = ("", "accept", "flag")
REVIEWER_ROLES = ("", "clinician", "stand-in")
CARD_REQUIRED = (
    "name",
    "schema",
    "version",
    "purpose",
    "provenance",
    "synthetic",
    "used_by",
    "splits",
    "review",
    "limitations",
)


class DatasetError(Exception):
    """A dataset rule is violated. The message lists every problem found."""


def canonical(item: dict) -> str:
    return json.dumps(item, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def item_sha256(item: dict) -> str:
    return hashlib.sha256(canonical(item).encode("utf-8")).hexdigest()


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path: Path) -> list[dict]:
    items = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise DatasetError(f"{path}:{n}: invalid JSON ({exc.msg})") from exc
    return items


def write_jsonl(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(canonical(i) + "\n" for i in sorted(items, key=lambda i: i["id"]))
    path.write_text(body, encoding="utf-8")


def family_rank(salt: str, family: str) -> str:
    return hashlib.sha256(f"{salt}:{family}".encode()).hexdigest()


def assign_families(
    families: dict[str, list[dict]],
    stratum_of,
    ratios: dict[str, float],
    salt: str,
) -> dict[str, str]:
    """Deterministic, stratified, proportional family -> split assignment.

    Within each stratum, families are ordered by sha256(salt:family). Each next family goes to
    the split with the largest deficit against its target share (ties: test, dev, train), so
    even small strata reach the test split first.
    """
    order = [s for s in ("test", "dev", "train") if ratios.get(s, 0) > 0]
    strata: dict[str, list[str]] = defaultdict(list)
    for fam, items in families.items():
        strata[stratum_of(items)].append(fam)
    out: dict[str, str] = {}
    for key in sorted(strata):
        fams = sorted(strata[key], key=lambda f: family_rank(salt, f))
        count = dict.fromkeys(order, 0)
        for i, fam in enumerate(fams):
            split = max(order, key=lambda s: (ratios[s] * (i + 1) - count[s], -order.index(s)))
            count[split] += 1
            out[fam] = split
    return out


@dataclass
class Dataset:
    name: str
    root: Path
    card: dict
    items: dict[str, list[dict]] = field(default_factory=dict)  # split -> items
    manifest: dict | None = None

    # -- loading ---------------------------------------------------------------------------
    @classmethod
    def load(cls, name: str, base: Path = DATASETS_DIR) -> Dataset:
        root = base / name
        card_path = root / "card.yaml"
        if not card_path.exists():
            raise DatasetError(f"{name}: card.yaml missing")
        card = yaml.safe_load(card_path.read_text(encoding="utf-8"))
        ds = cls(name=name, root=root, card=card)
        for split in SPLITS:
            path = root / "splits" / f"{split}.jsonl"
            ds.items[split] = read_jsonl(path) if path.exists() else []
        mpath = root / "manifest.json"
        ds.manifest = json.loads(mpath.read_text(encoding="utf-8")) if mpath.exists() else None
        return ds

    @property
    def schema(self) -> dict:
        return SCHEMAS[self.card["schema"]]

    def all_items(self) -> list[tuple[str, dict]]:
        return [(s, i) for s in SPLITS for i in self.items[s]]

    def text(self, item: dict) -> str:
        return self.schema["text"](item)

    @property
    def frozen(self) -> dict:
        return (self.card.get("frozen") or {}).get("test") or {}

    # -- validation ------------------------------------------------------------------------
    def card_problems(self) -> list[str]:
        p = [f"card: missing {k!r}" for k in CARD_REQUIRED if k not in self.card]
        if p:
            return p
        if self.card["name"] != self.name:
            p.append("card: name does not match folder")
        if self.card["schema"] not in SCHEMAS:
            p.append(f"card: unknown schema {self.card['schema']!r}")
        if self.card["synthetic"] is not True:
            p.append("card: synthetic must be true (rule 6)")
        if "synthetic" not in str(self.card["provenance"]).lower():
            p.append("card: provenance must state the data is synthetic")
        p += review_problems(self.card["review"], "card.review", needs_decision=False)
        ratios = self.card["splits"].get("ratios", {})
        if set(ratios) != set(SPLITS) or abs(sum(ratios.values()) - 1) > 1e-9:
            p.append("card: splits.ratios must cover train/dev/test and sum to 1")
        if self.card["splits"].get("unit") != "family":
            p.append("card: splits.unit must be 'family'")
        if not self.card["splits"].get("salt"):
            p.append("card: splits.salt missing")
        return p

    def item_problems(self) -> list[str]:
        p: list[str] = []
        seen: set[str] = set()
        validate = self.schema["validate"]
        for _split, item in self.all_items():
            iid = item.get("id", "?")
            if iid in seen:
                p.append(f"{iid}: duplicate id")
            seen.add(iid)
            p += [f"{iid}: {msg}" for msg in validate(item)]
            p += [f"{iid}: {msg}" for msg in synthetic_problems(item)]
        return p

    def manifest_problems(self) -> list[str]:
        if self.manifest is None:
            return ["manifest.json missing"]
        p = []
        by_id = {r["id"]: r for r in self.manifest.get("items", [])}
        actual = {i["id"]: (s, i) for s, i in self.all_items()}
        for iid in sorted(set(by_id) - set(actual)):
            p.append(f"manifest lists {iid}, which is in no split file")
        for iid in sorted(set(actual) - set(by_id)):
            p.append(f"{iid} is missing from the manifest")
        for iid, (split, item) in actual.items():
            rec = by_id.get(iid)
            if rec is None:
                continue
            if rec.get("split") != split:
                p.append(f"{iid}: manifest split {rec.get('split')} != file split {split}")
            if rec.get("sha256") != item_sha256(item):
                p.append(f"{iid}: sha256 mismatch (item changed without rebuilding the manifest)")
            if rec.get("family") != item.get("family"):
                p.append(f"{iid}: manifest family mismatch")
            if rec.get("path") != f"splits/{split}.jsonl":
                p.append(f"{iid}: manifest path mismatch")
            p += review_problems(rec, iid)
        for split in SPLITS:
            path = self.root / "splits" / f"{split}.jsonl"
            want = (self.manifest.get("splits") or {}).get(split, {}).get("sha256")
            if path.exists() and want != file_sha256(path):
                p.append(f"manifest: splits/{split}.jsonl checksum mismatch")
        return p

    def family_problems(self) -> list[str]:
        where: dict[str, set[str]] = defaultdict(set)
        for split, item in self.all_items():
            where[item["family"]].add(split)
        return [
            f"family {fam} crosses splits {sorted(s)}"
            for fam, s in sorted(where.items())
            if len(s) > 1
        ]

    def frozen_problems(self) -> list[str]:
        """A frozen test split must be byte-identical to its recorded checksum."""
        fz = self.frozen
        if not fz:
            return ["test split is not frozen"] if self.items["test"] else []
        p = []
        sum_path = self.root / fz.get("checksum_file", "frozen/test.sha256")
        test_path = self.root / "splits" / "test.jsonl"
        if not sum_path.exists():
            return [f"frozen checksum file {sum_path.name} missing"]
        recorded = parse_sha256sum(sum_path).get("splits/test.jsonl")
        if not test_path.exists():
            return ["frozen test split file is missing"]
        if recorded != file_sha256(test_path):
            p.append(
                "FROZEN TEST SPLIT CHANGED: splits/test.jsonl no longer matches "
                f"{sum_path.relative_to(self.root)} (rule 7: never edit a frozen test set)"
            )
        if fz.get("n_items") != len(self.items["test"]):
            p.append(
                f"frozen test split had {fz.get('n_items')} items, now {len(self.items['test'])}"
            )
        return p

    def problems(self) -> list[str]:
        p = self.card_problems()
        if p:
            return p
        return (
            self.item_problems()
            + self.manifest_problems()
            + self.family_problems()
            + self.frozen_problems()
        )

    # -- building --------------------------------------------------------------------------
    def ingest(self, new_items: list[dict]) -> dict[str, int]:
        """Add authored items. New families get a split; frozen test families get nothing new."""
        existing_ids = {i["id"] for _, i in self.all_items()}
        family_split = {i["family"]: s for s, i in self.all_items()}
        errors = []
        validate = self.schema["validate"]
        for item in new_items:
            iid = item.get("id", "?")
            if iid in existing_ids:
                errors.append(f"{iid}: id already exists")
            errors += [f"{iid}: {m}" for m in validate(item)]
            errors += [f"{iid}: {m}" for m in synthetic_problems(item)]
            if self.frozen and family_split.get(item.get("family")) == "test":
                errors.append(f"{iid}: family {item['family']} is in the frozen test split")
        if len({i.get("id") for i in new_items}) != len(new_items):
            errors.append("duplicate ids among the new items")
        if errors:
            raise DatasetError("ingest refused:\n  " + "\n  ".join(errors))

        new_fams: dict[str, list[dict]] = defaultdict(list)
        for item in new_items:
            if item["family"] not in family_split:
                new_fams[item["family"]].append(item)
        ratios = dict(self.card["splits"]["ratios"])
        if self.frozen:
            ratios["test"] = 0.0
            total = ratios["train"] + ratios["dev"]
            ratios = {k: v / total for k, v in ratios.items()}
        family_split.update(
            assign_families(new_fams, self.schema["stratum"], ratios, self.card["splits"]["salt"])
        )
        added = dict.fromkeys(SPLITS, 0)
        for item in new_items:
            split = family_split[item["family"]]
            self.items[split].append(item)
            added[split] += 1
        self.write()
        return added

    def write(self) -> None:
        """Write split files and the manifest. Review fields survive for unchanged items."""
        old = {r["id"]: r for r in (self.manifest or {}).get("items", [])}
        records = []
        for split in SPLITS:
            path = self.root / "splits" / f"{split}.jsonl"
            if self.frozen and split == "test":
                if not path.exists():
                    raise DatasetError("frozen test split file missing; refusing to rewrite")
            else:
                write_jsonl(path, self.items[split])
            for item in sorted(self.items[split], key=lambda i: i["id"]):
                sha = item_sha256(item)
                prev = old.get(item["id"], {})
                keep = prev.get("sha256") == sha
                records.append(
                    {
                        "id": item["id"],
                        "family": item["family"],
                        "split": split,
                        "path": f"splits/{split}.jsonl",
                        "sha256": sha,
                        **{
                            k: (prev.get(k, "") if keep else "")
                            for k in REVIEW_FIELDS + REVIEW_EXTRA
                        },
                    }
                )
        self.manifest = {
            "dataset": self.name,
            "version": self.card["version"],
            "generated_by": "datasets.tools",
            "note": "Synthetic. Review fields per ADR 0005; empty = not reviewed.",
            "splits": {
                s: {
                    "n_items": len(self.items[s]),
                    "n_families": len({i["family"] for i in self.items[s]}),
                    "sha256": file_sha256(self.root / "splits" / f"{s}.jsonl"),
                }
                for s in SPLITS
            },
            "items": records,
        }
        (self.root / "manifest.json").write_text(
            json.dumps(self.manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )

    def freeze(self, today: date | None = None) -> str:
        """Record the test split checksum. Refuses if already frozen (rule 7)."""
        if self.frozen:
            raise DatasetError(f"{self.name}: test split is already frozen; it never changes")
        test_path = self.root / "splits" / "test.jsonl"
        if not self.items["test"]:
            raise DatasetError(f"{self.name}: no test items to freeze")
        digest = file_sha256(test_path)
        sum_path = self.root / "frozen" / "test.sha256"
        sum_path.parent.mkdir(parents=True, exist_ok=True)
        sum_path.write_text(f"{digest}  splits/test.jsonl\n", encoding="utf-8")
        self.card["frozen"] = {
            "test": {
                "date": (today or date.today()).isoformat(),
                "n_items": len(self.items["test"]),
                "checksum_file": "frozen/test.sha256",
            }
        }
        self.save_card()
        return digest

    def save_card(self) -> None:
        (self.root / "card.yaml").write_text(
            yaml.safe_dump(self.card, allow_unicode=True, sort_keys=False, width=100),
            encoding="utf-8",
        )

    def resplit(
        self, new_items: list[dict], reason: str, adr: str, today: date | None = None
    ) -> str:
        """Add items, re-assign EVERY family to train/dev/test and re-freeze the test split.

        Only allowed before any system has been evaluated on the test split. The caller must
        give the reason and the ADR that records it; the previous freeze is kept in
        `frozen_history` on the card. Returns the new test checksum.
        """
        if not self.frozen:
            raise DatasetError(f"{self.name}: not frozen; use ingest + freeze instead")
        if len(reason.strip()) < 20 or not adr.strip().startswith("ADR "):
            raise DatasetError("resplit needs a reason (>= 20 chars) and an 'ADR NNNN' reference")
        day = (today or date.today()).isoformat()
        sum_path = self.root / self.frozen["checksum_file"]
        history = self.card.setdefault("frozen_history", [])
        history.append(
            {
                **self.frozen,
                "test_sha256": "sha256:" + parse_sha256sum(sum_path)["splits/test.jsonl"],
                "superseded": day,
                "reason": reason.strip(),
                "adr": adr.strip(),
            }
        )
        del self.card["frozen"]
        old = [i for _, i in self.all_items()]
        ids = [i["id"] for i in old + new_items]
        if len(set(ids)) != len(ids):
            raise DatasetError("resplit refused: duplicate ids")
        validate = self.schema["validate"]
        errors = []
        for item in new_items:
            errors += [f"{item.get('id')}: {m}" for m in validate(item) + synthetic_problems(item)]
        if errors:
            raise DatasetError("resplit refused:\n  " + "\n  ".join(errors))
        families: dict[str, list[dict]] = defaultdict(list)
        for item in old + new_items:
            families[item["family"]].append(item)
        assignment = assign_families(
            families,
            self.schema["stratum"],
            self.card["splits"]["ratios"],
            self.card["splits"]["salt"],
        )
        self.items = {s: [] for s in SPLITS}
        for item in old + new_items:
            self.items[assignment[item["family"]]].append(item)
        self.write()
        return self.freeze(today)


def parse_sha256sum(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            out[name.strip().lstrip("*")] = digest
    return out


def review_problems(rec: dict, where: str, needs_decision: bool = True) -> list[str]:
    p = []
    role = rec.get("reviewer_role", "")
    if role not in REVIEWER_ROLES:
        p.append(f"{where}: reviewer_role must be clinician or stand-in (ADR 0005)")
    filled = [bool(rec.get(k)) for k in REVIEW_FIELDS]
    if any(filled) and not all(filled):
        p.append(f"{where}: reviewed_by, reviewer_role and review_date go together")
    decision = rec.get("review_decision", "")
    if decision not in REVIEW_DECISIONS:
        p.append(f"{where}: review_decision must be accept or flag")
    if needs_decision and bool(decision) != all(filled):
        p.append(f"{where}: a review needs a decision, and a decision needs a reviewer")
    return p


# -- leakage -------------------------------------------------------------------------------
@dataclass(frozen=True)
class Leak:
    kind: str  # family | exact | near
    a: str  # "<dataset>/<split>/<id>"
    b: str
    detail: str = ""

    def __str__(self) -> str:
        return f"LEAK [{self.kind}] {self.a} <-> {self.b} {self.detail}".rstrip()


def find_leaks(datasets: list[Dataset]) -> list[Leak]:
    """Leakage between different splits, within a dataset and across datasets.

    Any pair (x, y) where x and y are in different splits, or in different datasets where one of
    them is a test item, and that are not in the same family of the same dataset:
    exact normalised duplicate or near-duplicate -> leak. A family in two splits -> leak.
    """
    leaks: list[Leak] = []
    entries = []
    for ds in datasets:
        leaks += [Leak("family", ds.name, ds.name, msg) for msg in ds.family_problems()]
        for split, item in ds.all_items():
            text = ds.text(item)
            entries.append(
                (
                    ds.name,
                    split,
                    item["id"],
                    item["family"],
                    textnorm.text_sha256(text),
                    textnorm.shingles(text),
                )
            )
    for i, (da, sa, ia, fa, ha, sha) in enumerate(entries):
        for db, sb, ib, fb, hb, shb in entries[i + 1 :]:
            if da == db and sa == sb:
                continue  # same dataset, same split: not leakage
            if da != db and "test" not in (sa, sb):
                continue  # across datasets only test contamination matters
            if da == db and fa == fb:
                continue  # family crossing is reported above
            a, b = f"{da}/{sa}/{ia}", f"{db}/{sb}/{ib}"
            if ha == hb:
                leaks.append(Leak("exact", a, b))
                continue
            near, j, c = textnorm.is_near_duplicate(sha, shb)
            if near:
                leaks.append(Leak("near", a, b, f"(jaccard {j:.2f}, containment {c:.2f})"))
    return leaks


def discover(base: Path = DATASETS_DIR) -> list[str]:
    return sorted(p.parent.name for p in base.glob("*/card.yaml"))
