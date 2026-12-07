"""clinic-tts: Kokoro-82M (ADR 0004, ADR 0025). EN voice af_heart; UR via hf_alpha + Devanagari.

Runs inside its own container (clinic-tts, image clinic-tts:0.1), internal network only. The
GPL-3.0 G2P chain runs in a child process (services.speech.g2p_worker); this process loads only
the Kokoro acoustic model (kokoro.model, Apache-2.0) and refuses to start if any G2P module is
imported here.

TTS never speaks model-generated text (CLAUDE.md rule 1): callers send approved template TTS
forms or type-validated slot values rendered by the outbound gate.

Endpoints
- GET  /health
- POST /v1/speak      {"lang": "en"|"ur", "text"} -> streamed PCM16 24 kHz, one chunk per phrase
- POST /v1/template   {"key", "version", "content_sha256", "lang", "slots": {name: tts_text}}
                      -> cached static audio + live slot audio, streamed; 409 if the cached audio
                      is not for exactly this approved content (re-synthesise first)
- POST /v1/prerender  {"templates": [...]} (services.speech.template_audio.voice_templates)
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import threading
import time
import types
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

from services.speech import runtime
from services.speech.template_audio import StaleTemplateAudio, TemplateAudioCache

SAMPLE_RATE = 24_000
VOICES = {"en": "af_heart", "ur": "hf_alpha"}
LANG_CODES = {"en": "a", "ur": "h"}
GPL_MODULES = ("misaki", "phonemizer", "espeakng_loader")
_ARABIC = re.compile(r"[؀-ۿ]")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
CACHE_ROOT = Path("/var/cache/clinic-tts")


def load_kmodel_class():  # noqa: ANN201
    """Import kokoro.model WITHOUT kokoro/__init__.py (which imports the G2P pipeline)."""
    spec = importlib.util.find_spec("kokoro")
    if spec is None or not spec.submodule_search_locations:
        raise SystemExit("kokoro not installed")
    pkg = types.ModuleType("kokoro")
    pkg.__path__ = list(spec.submodule_search_locations)
    sys.modules["kokoro"] = pkg
    from loguru import logger  # noqa: PLC0415

    # kokoro/__init__.py normally does this. Without it, kokoro.model logs every phoneme string
    # at DEBUG: text-derived content must never reach container logs (H11-C6).
    logger.remove()
    logger.disable("kokoro")
    from kokoro.model import KModel  # noqa: PLC0415

    return KModel


def gpl_modules_loaded() -> list[str]:
    return sorted(m for m in sys.modules if m.split(".")[0] in GPL_MODULES)


class G2P:
    def __init__(self, repo: str) -> None:
        self.proc = subprocess.Popen(  # noqa: S603 - fixed argv, our own module
            [sys.executable, "-m", "services.speech.g2p_worker", repo],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self.lock = threading.Lock()
        if json.loads(self._readline()).get("ready") is not True:
            raise SystemExit("G2P worker failed to start")

    def _readline(self) -> str:
        assert self.proc.stdout is not None  # noqa: S101
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("G2P worker exited")
        return line

    def __call__(self, lang: str, text: str) -> list[tuple[str, str]]:
        assert self.proc.stdin is not None  # noqa: S101
        with self.lock:
            self.proc.stdin.write(json.dumps({"lang": LANG_CODES[lang], "text": text}) + "\n")
            self.proc.stdin.flush()
            out = json.loads(self._readline())
        if "error" in out:
            raise RuntimeError(out["error"])
        return [(g, p) for g, p in out["chunks"] if p]


class Tts:
    def __init__(self, args) -> None:  # noqa: ANN001
        import torch  # noqa: PLC0415

        self.torch = torch
        kdir = runtime.pinned_dir(args.model, args.revision)
        self.g2p = G2P(args.model)
        KModel = load_kmodel_class()  # noqa: N806
        self.model = (
            KModel(
                repo_id=args.model,
                config=str(Path(kdir, "config.json")),
                model=str(Path(kdir, "kokoro-v1_0.pth")),
            )
            .to("cuda")
            .eval()  # fmt: skip
        )
        self.packs = {
            lang: torch.load(Path(kdir, "voices", f"{v}.pt"), weights_only=True)
            for lang, v in VOICES.items()
        }
        loaded = gpl_modules_loaded()
        if loaded:
            raise SystemExit(f"REFUSED: GPL G2P modules imported in the server process: {loaded}")
        self.lock = threading.Lock()
        self.max_chars = args.max_model_len
        self.ids = {"model": args.model, "revision": args.revision, "voices": VOICES}
        self.cache = TemplateAudioCache(CACHE_ROOT, f"{args.model}@{args.revision}", VOICES)

    def check(self, lang: str, text: str) -> None:
        if lang not in VOICES:
            raise ValueError(f"unsupported language {lang!r}")
        if not text.strip() or len(text) > self.max_chars:
            raise ValueError("empty or too long")
        if lang == "ur" and (_ARABIC.search(text) or not _DEVANAGARI.search(text)):
            raise ValueError("Urdu speech needs the Devanagari TTS form (urdu-script-convention)")

    def chunks(self, lang: str, text: str):  # noqa: ANN201 - yields PCM16 bytes per phrase
        torch = self.torch
        pack = self.packs[lang]
        for _g, ps in self.g2p(lang, text):
            ps = ps[:510]
            with self.lock, torch.inference_mode():
                audio = self.model(ps, pack[len(ps) - 1], 1.0)
            pcm = (audio.clamp(-1, 1) * 32767).to(torch.int16).cpu().numpy().tobytes()
            yield pcm

    def synth_all(self, lang: str, text: str) -> bytes:
        self.check(lang, text)
        return b"".join(self.chunks(lang, text))


def build_app(args):  # noqa: ANN001, ANN201

    tts = Tts(args)
    tts.synth_all("en", "Warm up.")
    tts.synth_all("ur", "जी।")
    slots = threading.BoundedSemaphore(args.max_num_seqs)
    app = FastAPI(title="clinic-tts", docs_url=None, redoc_url=None, openapi_url=None)
    media = f"audio/L16;rate={SAMPLE_RATE};channels=1"

    def guarded(gen):  # noqa: ANN001, ANN202
        try:
            yield from gen
        finally:
            slots.release()

    def acquire() -> None:
        if not slots.acquire(blocking=False):
            raise HTTPException(503, "busy: max-num-seqs reached")

    @app.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "service": "clinic-tts",
            **tts.ids,
            "gpu_memory_utilization": args.gpu_memory_utilization,
            "max_num_seqs": args.max_num_seqs,
            "gpl_modules_in_server_process": gpl_modules_loaded(),
            "g2p_worker_pid": tts.g2p.proc.pid,
            "gpu": runtime.gpu_stats(),
        }

    @app.post("/v1/speak")
    def speak(body: dict) -> StreamingResponse:
        lang, text = body.get("lang", ""), body.get("text", "")
        try:
            tts.check(lang, text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        acquire()
        return StreamingResponse(guarded(tts.chunks(lang, text)), media_type=media)

    @app.post("/v1/template")
    def template(body: dict) -> StreamingResponse:
        lang = body.get("lang", "")
        try:
            plan = tts.cache.plan(body["key"], int(body["version"]), body["content_sha256"], lang)
        except StaleTemplateAudio as exc:
            raise HTTPException(409, exc.code) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, f"bad request: {exc}") from exc
        values = body.get("slots") or {}
        for seg in plan:
            if seg.kind == "slot":
                if seg.value not in values:
                    raise HTTPException(422, f"missing slot {seg.value}")
                try:
                    tts.check(lang, values[seg.value])
                except ValueError as exc:
                    raise HTTPException(422, f"slot {seg.value}: {exc}") from exc
        acquire()

        def gen():  # noqa: ANN202
            for seg in plan:
                if seg.kind == "text":
                    yield tts.cache.read(seg)
                else:
                    yield from tts.chunks(lang, values[seg.value])

        return StreamingResponse(guarded(gen()), media_type=media)

    @app.post("/v1/prerender")
    def prerender(body: dict) -> dict:
        t0 = time.perf_counter()
        results = [tts.cache.prerender(t, tts.synth_all) for t in body.get("templates", [])]
        return {"results": results, "seconds": round(time.perf_counter() - t0, 2)}

    return app


def main() -> None:
    p = runtime.base_parser("clinic-tts")
    p.add_argument("--model", required=True)
    p.add_argument("--revision", required=True)
    args = p.parse_args()
    runtime.require_offline()
    runtime.apply_gpu_cap(args.gpu_memory_utilization)
    import uvicorn  # noqa: PLC0415

    app = build_app(args)
    runtime.mark_ready()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
