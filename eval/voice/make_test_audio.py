"""TTS-GENERATED TEST AUDIO for the /call Playwright spec (Phase 7 part 2 item 12, ADR 0026).

    uv run python -m eval.voice.make_test_audio      # -> apps/web/e2e-gateway/audio/*.wav

Every clip is synthesised by our own clinic-tts (inside its container; no published port) from
text written here (synthetic, no patient). FUNCTIONAL TESTS ONLY: never used for any accuracy or
latency claim (one synthetic voice, clean audio). Chromium's fake microphone loops a file, so
each clip is: lead-in silence, the utterance(s) separated by silence, then a long silence tail.
Files are gitignored and regenerated on demand.
"""

from __future__ import annotations

import audioop  # noqa: S403 - stdlib (3.12)
import json
import subprocess
import wave
from pathlib import Path

OUT = Path("apps/web/e2e-gateway/audio")
RATE = 16000
LABEL = "TTS-GENERATED TEST AUDIO - functional tests only, never accuracy claims"
CLIPS: dict[str, list[tuple[float, str]]] = {
    # (silence seconds before, text)
    "red_flag": [
        (3.0, "I have crushing chest pain going into my left arm and I am sweating a lot.")
    ],
    "barge_in": [(4.0, "Hello, I have a question about my appointment next week please.")],
    "decline": [(3.0, "No thanks.")],
    "booking": [
        (2.0, "Yes."),
        (24.0, "I would like to book an appointment please."),
        (22.0, "Yes."),
    ],
    "silence": [],
}
TAIL_S = 180.0


def speak(text: str) -> bytes:
    code = (
        "import json,sys,urllib.request as u;"
        "r=u.Request('http://127.0.0.1:8000/v1/speak',data=json.dumps({'lang':'en','text':"
        + json.dumps(text)
        + "}).encode(),headers={'Content-Type':'application/json'});"
        "sys.stdout.buffer.write(u.urlopen(r,timeout=120).read())"
    )
    pcm24 = subprocess.run(  # noqa: S603
        ["docker", "exec", "clinic-tts", "python3", "-c", code],  # noqa: S607
        capture_output=True,
        check=True,
    ).stdout
    return audioop.ratecv(pcm24, 2, 1, 24000, RATE, None)[0]


def silence(seconds: float) -> bytes:
    return b"\0\0" * int(seconds * RATE)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    meta = {"label": LABEL, "clips": {}}
    for name, parts in CLIPS.items():
        pcm = b"".join(silence(gap) + speak(text) for gap, text in parts) + silence(TAIL_S)
        with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(RATE)
            w.writeframes(pcm)
        meta["clips"][name] = [t for _g, t in parts]
    (OUT / "LABEL.json").write_text(json.dumps(meta, indent=1))
    print(f"{LABEL}: {', '.join(CLIPS)} -> {OUT}")


if __name__ == "__main__":
    main()
