"""Build datasets/speech_recordings/manifest.json from recorded files (offline, no network).

    uv run python -m datasets.speech_recordings.build_manifest --speakers speakers.json

- Audio lives under datasets/speech_recordings/audio/<speaker_id>/ (gitignored: never committed).
- File names: <speaker_id>_<utt_id>_t<take>.<ext>, e.g. S01_rd07_t1.m4a. Anything else is refused.
- Each item gets its sha256, the reference text and drug names from the script sheet, and the
  split of that sheet. The TEST sheet's checksum must match frozen/script_test.sha256 (the
  sheet is never edited after freezing; rule 7).
- `speakers.json` (on-premises, not committed if it holds anything but ids) lists speaker_id,
  consent_ref, l1, device. Speakers without a consent_ref are refused.
- Duration uses ffprobe when it is installed; otherwise null.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = re.compile(r"^(S\d{2})_(r[dt]\d{2})_t(\d+)\.(m4a|wav|mp3|ogg|opus|flac|aac)$")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def duration(path: Path) -> float | None:
    if shutil.which("ffprobe") is None:
        return None
    out = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],  # noqa: S607
        capture_output=True, text=True, check=False, timeout=30,
    )  # fmt: skip
    try:
        return round(float(out.stdout.strip()), 2)
    except ValueError:
        return None


def load_sheets() -> tuple[dict[str, dict], dict[str, str]]:
    frozen = (HERE / "frozen" / "script_test.sha256").read_text().split()[0]
    if sha256(HERE / "script_test.csv") != frozen:
        raise SystemExit("script_test.csv does not match frozen/script_test.sha256: refusing")
    rows, sums = {}, {}
    for split in ("dev", "test"):
        path = HERE / f"script_{split}.csv"
        sums[split] = sha256(path)
        with path.open(encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                rows[r["utt_id"]] = r
    return rows, sums


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--speakers", type=Path, required=True)
    ap.add_argument("--audio", type=Path, default=HERE / "audio")
    ap.add_argument("--out", type=Path, default=HERE / "manifest.json")
    args = ap.parse_args()
    sheet, sums = load_sheets()
    speakers = {s["speaker_id"]: s for s in json.loads(args.speakers.read_text(encoding="utf-8"))}
    for sid, s in speakers.items():
        if not s.get("consent_ref"):
            raise SystemExit(f"{sid}: no consent_ref, refusing")
    items = []
    for path in sorted(p for p in args.audio.rglob("*") if p.is_file()):
        m = NAME.match(path.name)
        if not m:
            raise SystemExit(f"unexpected file name: {path.name} (want S01_rd07_t1.m4a)")
        sid, utt, take, _ = m.groups()
        if sid not in speakers or speakers[sid].get("withdrawn"):
            raise SystemExit(f"{path.name}: speaker {sid} unknown or withdrawn")
        if utt not in sheet:
            raise SystemExit(f"{path.name}: utterance {utt} is not on a script sheet")
        r = sheet[utt]
        items.append({
            "path": f"audio/{path.relative_to(args.audio)}", "sha256": sha256(path),
            "speaker_id": sid,
            "utt_id": utt, "split": r["split"], "family": r["family"], "take": int(take),
            "language": r["language"], "duration_s": duration(path),
            "reference_text": r["text"], "drug_names": r["drug_names"].split(";"),
            "formulary_ids": r["formulary_ids"].split(";"), "notes": "",
            "reviewed_by": "", "reviewer_role": "", "review_date": "",
        })  # fmt: skip
    manifest = {
        "dataset": "speech_recordings",
        "synthetic_content": True,
        "convention": "docs/design/urdu-script-convention.md",
        "script_sheets": {k: {"file": f"script_{k}.csv", "sha256": v} for k, v in sums.items()},
        "speakers": list(speakers.values()),
        "items": items,
    }
    args.out.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(items)} items, {len(speakers)} speakers -> {args.out}")


if __name__ == "__main__":
    main()
