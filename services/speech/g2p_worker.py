"""Kokoro G2P worker: a SEPARATE PROCESS inside clinic-tts only (ADR 0025 §3, docs/licences.md).

The G2P chain (misaki -> phonemizer-fork / espeakng-loader / espeak-ng) includes GPL-3.0
components. They are loaded only in this process, which the TTS server starts as a child and
talks to over stdin/stdout (one JSON object per line). The server process never imports them
(it checks, and refuses to start otherwise). Nothing here is linked into project code elsewhere.

Request:  {"lang": "a" | "h", "text": "..."}
Response: {"chunks": [[graphemes, phonemes], ...]} or {"error": "..."}
"""

from __future__ import annotations

import json
import sys


def main() -> None:
    from kokoro import KPipeline  # noqa: PLC0415 - GPL chain loads here, in this process only

    repo = sys.argv[1]
    pipes = {code: KPipeline(lang_code=code, repo_id=repo, model=False) for code in ("a", "h")}
    print(json.dumps({"ready": True}), flush=True)
    for line in sys.stdin:
        try:
            req = json.loads(line)
            chunks = [[r.graphemes, r.phonemes] for r in pipes[req["lang"]](req["text"])]
            print(json.dumps({"chunks": chunks}, ensure_ascii=False), flush=True)
        except Exception as exc:  # noqa: BLE001 - report to the parent, keep serving
            print(json.dumps({"error": f"{type(exc).__name__}: {exc}"}), flush=True)


if __name__ == "__main__":
    main()
