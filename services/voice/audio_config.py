"""Per-language voice audio settings: VAD, the barge-in profile and the "unclear audio" checks
(owner items 3-4, 2026-12-22; ADR 0030).

Pure Python (no torch, no model): clinic-voice decides per call which profile clinic-asr's
endpointer uses (`normal` while the caller has the floor, `barge` while the assistant or a staff
reply is speaking), and whether a final transcript is SUSPECT ("[unclear audio]": never acted
on, the rules still run, shown greyed out to staff).

Defaults are starting points chosen from published defaults and our one DEV measurement, NOT
from a noise study (there is no recorded noise set yet; owner manual testing is the evidence).
Why each value, in short (the full reasoning is in ADR 0030 §3):

- `threshold` (Silero speech probability to open a turn): Silero's own default is 0.5 (English
  stays there). Urdu 0.6: the owner heard background noise open turns in Urdu mode, and the Urdu
  adapter then turns that noise into plausible-looking Urdu text that passes the compression
  check, so the cost of a false turn is higher in Urdu; a higher bar trades a little sensitivity
  to quiet speech for fewer false turns.
- `min_speech_ms` (voiced time before a turn opens): ADR 0025 used 200 ms; Silero's own default
  `min_speech_duration_ms` is 250. English 250, Urdu 300 (short noise bursts: door, cough,
  keyboard rarely last 300 ms of continuous "speech").
- `silence_ms` (end of turn): 400 ms for both, the measured setting (ADR 0004, latency budget
  stage 1). No evidence yet that Urdu needs longer; raising it costs latency on every turn.
- `min_rms_dbfs` (frame energy floor; quieter frames never count as speech): far-field office
  speech and fan noise sit around -55 to -45 dBFS in a browser after noise suppression and AGC,
  close talk around -30 to -20 dBFS. English -50, Urdu -45.
- `max_speech_ms`: a turn that never ends (steady noise held above the threshold) is closed at
  20 s, so the call can never wait forever on a turn that is not speech.
- Barge-in profile (while we speak): threshold 0.8, 400 ms, -35 dBFS for both languages; echo of
  our own audio and room speech must not cut a prompt, a caller talking into the phone still can.
- V-6 (owner call 2026-12-23: prompts, especially the identity questions, cut by echo, noise and
  short sounds), per language, starting points NOT measured on a noise set:
  - barge `threshold` 0.85 (was 0.8): clear speech into the phone gives Silero ~0.95+ on nearly
    every frame; residual echo and room noise sit lower. Once open, the hysteresis (0.70) holds.
  - barge `min_speech_ms` English 600, Urdu 700 (was 400): coughs, clicks, a door, "hmm", "yes",
    "ji", "haan ji", "achha" (back-channels said while the other side talks, usual on Pakistani
    phone calls, more so in Urdu) last about 150-600 ms; a real interruption ("no, I want to
    cancel") is a phrase. The prompt stops ~0.6-0.7 s after the caller starts: still a barge-in.
  - barge `onset_gap_ms` 64 (2 frames): the 600 / 700 ms must be SUSTAINED; a dip of up to 64 ms
    between syllables does not restart the count (so real speech is not penalised by the stricter
    numbers), a longer pause does (so two short sounds never add up).
  - barge `min_rms_dbfs` -32 (was -35): close talk after browser AGC is -30 to -20 dBFS, so all of
    it still passes; echo residue and room speech at -35 to -32 (half the power) no longer do.
  - `barge_grace_ms` 1000: speech that begins in the first second of our speaking (after silence)
    never cuts it. That is where the browser's echo canceller re-converges and where our own audio
    first comes back (downlink + browser output + capture + uplink, ~0.15-0.4 s) and could have
    reached 600 ms. Such an utterance is "[unclear audio]" (`barge_grace`): the rules run, it is
    never acted on, and it is not answered with "please repeat" (we have just asked).
  - `barge_tail_ms` 400: the barge profile stays 400 ms after our last audio was sent, because
    the end of our audio (and its echo) reaches clinic-asr ~0.15-0.4 s later; the caller's answer
    cannot arrive that early (human reaction ~0.2 s on top), and speech that starts in the tail
    still opens a turn, with its audio kept, as soon as the normal profile is back.
- U-3 / U-4 (owner call test 2026-12-24, ADR 0038 §9-10; starting points, NOT measured on a noise
  set; owner manual testing is the evidence):
  - `silence_ms` (end of turn) English **800**, Urdu **900** (was 400 for both): callers were cut
    off mid-sentence. Ordinary within-sentence pauses (breath, "uh", looking for a word) run
    200-600 ms; end-of-turn gaps in conversation are typically 500-1000 ms. 800 ms waits out
    nearly all within-sentence pauses and adds ~0.4 s to each reply. Urdu +100 ms: callers often
    pause before the verb, which comes last in Urdu ("mujhe ... appointment ... cancel karni hai").
  - `digits_silence_ms` English **1200**, Urdu **1300**: used while the caller gives an MRN,
    phone number, date of birth, code, date or time (an identity step is open, or the words so
    far end in a number, a month or a time word). People read numbers in groups ("0300 ...
    1234 ... 567") and look at a card between groups: 0.8-1.2 s pauses are usual. Urdu number
    words are longer and compound ("انیس سو پچاسی"). A turn never ends in the middle of a digit
    sequence: an identity answer that is too short to be complete is held (up to
    `digit_hold_ms`, 2500) and joined with what the caller says next.
  - Barge-in (while we speak), between V-6's strict values and the earlier ones: `threshold`
    **0.82** (V-6 0.85, earlier 0.8), `min_speech_ms` English **500** / Urdu **600** (V-6 600 /
    700, earlier 400), `min_rms_dbfs` **-33** (V-6 -32, earlier -35), `barge_grace_ms` **700**
    (V-6 1000, earlier 0). Clear speech into the phone (Silero 0.9+, -30 to -20 dBFS) still
    passes every gate, and the prompt now stops ~0.5 s (Urdu ~0.6 s) after the caller starts
    instead of ~0.6-0.7 s. A deliberate interruption is a phrase ("no wait", "ruko", "I want to
    cancel"); single-word back-channels ("ji", "haan", "ok": 150-400 ms) stay below both minima,
    and Urdu keeps 100 ms more for "haan ji" / "achha ji". Echo onset is covered by the 700 ms
    grace (our audio comes back after ~0.15-0.4 s); Silero-uncertain echo (< 0.82) and room
    speech or echo residue at -35 to -34 dBFS stay out. The 64 ms onset gap and the 400 ms tail
    are unchanged.
- Whisper confidence (`QualityLimits`): Whisper's own decoding defaults are no-speech
  probability > 0.6 together with average log-probability < -1.0 ("silence"), and compression
  ratio > 2.4 ("repetitive"); we keep those, add a minimum duration and a minimum energy for the
  whole utterance. Urdu: no-speech 0.5 (stricter, same reason as the VAD threshold).
- V-3 (owner call 2026-12-22, noise transcribed as "بھائی", "It's a very good part.", "ملکی ہے"):
  - average log-probability on its own below **-1.0** (was -1.5) is unclear. -1.0 is the line at
    which Whisper itself treats a decode as failed and retries at a higher temperature; a call
    cannot retry, so it asks the caller again.
  - **hallucination**: a phrase Whisper is known to invent from noise ("thank you", "thanks for
    watching", "subscribe", "شکریہ", "بھائی" ...), heard on its own.
  - **short_fragment**: 2 words or fewer that are NOT one of the call's closed answers (yes /
    haan / ji, digits, "pehla", "doosra wala", "next", "staff", "fees" ...). A real one- or
    two-word answer is always one of those; noise fragments ("آئے", "ملکی ہے") are not.

Override without a code change: `CLINIC_VOICE_AUDIO_CONFIG` = path of a JSON file such as
`{"ur": {"vad": {"threshold": 0.65}, "quality": {"no_speech_prob_max": 0.45}}}`. Unknown keys or
out-of-range values are refused at start (fail loudly, never silently ignored).
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import asdict, dataclass, field, replace
from typing import Any

LANGUAGES = ("en", "ur")


@dataclass(frozen=True)
class VadProfile:
    threshold: float  # Silero speech probability to open a turn (hysteresis: -0.15 to stay)
    min_speech_ms: int  # voiced time before a turn opens
    silence_ms: int  # silence that ends a turn
    min_rms_dbfs: float  # frames quieter than this never count as speech
    max_speech_ms: int = 20_000  # a turn longer than this is closed (steady noise never hangs)
    onset_gap_ms: int = 0  # V-6: short dips inside an onset that do not restart min_speech_ms

    def check(self) -> None:
        if not 0.05 <= self.threshold <= 0.95:
            raise ValueError("vad.threshold must be in [0.05, 0.95]")
        if not 32 <= self.min_speech_ms <= 2000:
            raise ValueError("vad.min_speech_ms must be in [32, 2000]")
        if not 100 <= self.silence_ms <= 3000:
            raise ValueError("vad.silence_ms must be in [100, 3000]")
        if not -90.0 <= self.min_rms_dbfs <= -10.0:
            raise ValueError("vad.min_rms_dbfs must be in [-90, -10]")
        if not 3000 <= self.max_speech_ms <= 60_000:
            raise ValueError("vad.max_speech_ms must be in [3000, 60000]")
        if not 0 <= self.onset_gap_ms <= 500:
            raise ValueError("vad.onset_gap_ms must be in [0, 500]")

    def params(self) -> dict[str, Any]:
        """What clinic-asr's `{"type": "vad", ...}` control message carries."""
        return asdict(self)


@dataclass(frozen=True)
class QualityLimits:
    no_speech_prob_max: float = 0.6  # with avg_logprob < no_speech_logprob: "no speech"
    no_speech_logprob: float = -1.0
    avg_logprob_min: float = -1.0  # alone: Whisper's own low-confidence line (V-3, 2026-12-22)
    compression_max: float = 2.4  # Whisper's repetition heuristic (ADR 0025 §2)
    min_duration_s: float = 0.25
    min_rms_dbfs: float = -50.0
    max_fragment_words: int = 2  # this many words or fewer: unclear unless a closed answer

    def check(self) -> None:
        if not 0.05 <= self.no_speech_prob_max <= 0.99:
            raise ValueError("quality.no_speech_prob_max must be in [0.05, 0.99]")
        if not -5.0 <= self.avg_logprob_min <= 0.0 or not -5.0 <= self.no_speech_logprob <= 0.0:
            raise ValueError("quality log-probability limits must be in [-5, 0]")
        if not 0 <= self.max_fragment_words <= 4:
            raise ValueError("quality.max_fragment_words must be in [0, 4]")
        if not 1.0 <= self.compression_max <= 5.0:
            raise ValueError("quality.compression_max must be in [1, 5]")
        if not 0.0 <= self.min_duration_s <= 2.0:
            raise ValueError("quality.min_duration_s must be in [0, 2]")
        if not -90.0 <= self.min_rms_dbfs <= -10.0:
            raise ValueError("quality.min_rms_dbfs must be in [-90, -10]")


@dataclass(frozen=True)
class LanguageAudio:
    vad: VadProfile
    barge: VadProfile
    quality: QualityLimits = field(default_factory=QualityLimits)
    # V-6 (2026-12-23), applied by clinic-voice (not sent to clinic-asr):
    barge_grace_ms: int = 0  # speech that starts this soon after we start speaking never cuts
    barge_tail_ms: int = 0  # the barge profile stays this long after we stop (echo tail)
    # U-3 (2026-12-24): end of turn while the caller gives digits, a date or a time
    digits_silence_ms: int = 1200
    digit_hold_ms: int = 2500  # an incomplete identity answer waits this long for the rest

    def check(self) -> None:
        self.vad.check()
        self.barge.check()
        self.quality.check()
        if not 0 <= self.barge_grace_ms <= 3000:
            raise ValueError("barge_grace_ms must be in [0, 3000]")
        if not 0 <= self.barge_tail_ms <= 1000:
            raise ValueError("barge_tail_ms must be in [0, 1000]")
        if not self.vad.silence_ms <= self.digits_silence_ms <= 3000:
            raise ValueError("digits_silence_ms must be in [vad.silence_ms, 3000]")
        if not 500 <= self.digit_hold_ms <= 8000:
            raise ValueError("digit_hold_ms must be in [500, 8000]")

    def digits_profile(self) -> VadProfile:
        """The caller's profile while digits / a date / a time are being given (U-3)."""
        return replace(self.vad, silence_ms=self.digits_silence_ms)


DEFAULTS: dict[str, LanguageAudio] = {
    "en": LanguageAudio(
        vad=VadProfile(threshold=0.5, min_speech_ms=250, silence_ms=800, min_rms_dbfs=-50.0),
        barge=VadProfile(
            threshold=0.82, min_speech_ms=500, silence_ms=400, min_rms_dbfs=-33.0, onset_gap_ms=64
        ),  # fmt: skip
        quality=QualityLimits(min_duration_s=0.25, min_rms_dbfs=-50.0),
        barge_grace_ms=700,
        barge_tail_ms=400,
        digits_silence_ms=1200,
    ),
    "ur": LanguageAudio(
        vad=VadProfile(threshold=0.6, min_speech_ms=300, silence_ms=900, min_rms_dbfs=-45.0),
        barge=VadProfile(
            threshold=0.82, min_speech_ms=600, silence_ms=400, min_rms_dbfs=-33.0, onset_gap_ms=64
        ),  # fmt: skip
        quality=QualityLimits(no_speech_prob_max=0.5, min_duration_s=0.3, min_rms_dbfs=-45.0),
        barge_grace_ms=700,
        barge_tail_ms=400,
        digits_silence_ms=1300,
    ),
}


def _merge(base: Any, over: dict, where: str) -> Any:  # noqa: ANN401 - dataclass instance
    if not isinstance(over, dict):
        raise ValueError(f"{where}: expected an object")
    names = set(base.__dataclass_fields__)
    unknown = set(over) - names
    if unknown:
        raise ValueError(f"{where}: unknown keys {sorted(unknown)}")
    kw = {}
    for k, v in over.items():
        cur = getattr(base, k)
        if isinstance(cur, (VadProfile, QualityLimits)):
            kw[k] = _merge(cur, v, f"{where}.{k}")
        elif isinstance(cur, bool) or not isinstance(v, (int, float)) or isinstance(v, bool):
            raise ValueError(f"{where}.{k}: expected a number")
        else:
            kw[k] = type(cur)(v)
    return replace(base, **kw)


def load(path: str | None = None) -> dict[str, LanguageAudio]:
    """Defaults, overridden by the JSON file at `path` (or CLINIC_VOICE_AUDIO_CONFIG)."""
    path = path if path is not None else os.environ.get("CLINIC_VOICE_AUDIO_CONFIG") or None
    cfg = dict(DEFAULTS)
    if path:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or set(data) - set(LANGUAGES):
            raise ValueError(f"audio config: top-level keys must be among {LANGUAGES}")
        for lang, over in data.items():
            cfg[lang] = _merge(cfg[lang], over, lang)
    for la in cfg.values():
        la.check()
    return cfg


# V-3 (owner call 2026-12-22): phrases Whisper is known to produce from noise, music or silence
# (training-data captions: "thank you", "thanks for watching", "subscribe"; for Urdu "شکریہ",
# "بھائی", subscribe requests). Heard ON ITS OWN, such a phrase is "[unclear audio]": a caller
# who really means "thank you" loses nothing (it is never an action), and noise is never acted
# on. Compared after `fold` (case, punctuation, inner spaces).
_HALLUCINATIONS_RAW = (
    "thank you", "thank you very much", "thanks", "thanks for watching",
    "thank you for watching", "thank you so much for watching", "please subscribe",
    "subscribe", "like and subscribe", "bye", "bye bye", "you", "so", "oh", "hmm", "um", "uh",
    "it's a very good part", "music", "applause", "silence",
    "شکریہ", "بہت شکریہ", "بھائی", "بھائی جان", "سبسکرائب کریں", "سبسکرائب",
    "ویڈیو دیکھنے کا شکریہ", "ہم", "آئے", "ہے", "ok bye",
    "धन्यवाद", "शुक्रिया", "भाई",
)  # fmt: skip


def fold(text: str) -> str:
    """Lower case, Urdu / ASCII punctuation and repeated spaces removed (for closed lists)."""
    t = unicodedata.normalize("NFC", text or "").casefold()
    t = re.sub(r"[\s]+", " ", re.sub(r"[.,!?؟۔،\"'“”‘’\-…]", " ", t)).strip()
    return t


HALLUCINATIONS = frozenset(fold(x) for x in _HALLUCINATIONS_RAW)
# A short reply with one of these words is a request, not noise ("book please", "fees?",
# "chest pain", "اپائنٹمنٹ چاہیے"): never a short_fragment. Symptom words are here too so the
# classifier always sees them (the rules run on unclear text anyway, H01-C10).
DOMAIN_WORDS = frozenset(fold(x) for x in (
    "appointment", "appointments", "book", "booking", "doctor", "dr", "fees", "fee", "cancel",
    "reschedule", "change", "timing", "timings", "hours", "address", "location", "staff",
    "nurse", "report", "medicine", "refill", "pain", "dard", "bukhar", "fever", "chest",
    "breath", "saans", "bleeding", "khoon", "pregnant", "help", "emergency", "urdu", "english",
    "اپائنٹمنٹ", "ڈاکٹر", "فیس", "بکنگ", "بک", "کینسل", "منسوخ", "تبدیل", "درد", "بخار",
    "دوائی", "دوا", "رپورٹ", "وقت", "اوقات", "سانس", "خون", "سینے", "سینہ", "حاملہ", "مدد",
    "اردو", "انگریزی", "डॉक्टर", "दर्द", "बुख़ार",
))  # fmt: skip


def suspect_reasons(ev: dict, q: QualityLimits,
                    known: frozenset[str] = frozenset()) -> tuple[str, ...]:  # fmt: skip
    """Why a final transcript is "[unclear audio]" (empty = clear). Signals missing from the
    event (an older clinic-asr) are not counted; clinic-asr's own `suspect` flag always is.
    `known`: the closed answers a call accepts (yes / haan, digits, "pehla", "next", "staff",
    FAQ words ...), folded; a short reply is clear only if it is one of them (V-3)."""
    out: list[str] = []
    text = (ev.get("text") or "").strip()
    if not text:
        out.append("empty")
    f = fold(text)
    if f and f in HALLUCINATIONS:
        out.append("hallucination")
    elif (f and f not in known and len(f.split()) <= q.max_fragment_words
          and not any(ch.isdigit() for ch in f)
          and not any(w in DOMAIN_WORDS for w in f.split())):  # fmt: skip
        out.append("short_fragment")
    if ev.get("suspect"):
        out.append("asr_flag")
    cr = ev.get("compression_ratio")
    if isinstance(cr, (int, float)) and cr > q.compression_max:
        out.append("repetitive")
    nsp, alp = ev.get("no_speech_prob"), ev.get("avg_logprob")
    if isinstance(nsp, (int, float)) and isinstance(alp, (int, float)):
        if nsp > q.no_speech_prob_max and alp < q.no_speech_logprob:
            out.append("no_speech")
    if isinstance(alp, (int, float)) and alp < q.avg_logprob_min:
        out.append("low_confidence")
    dur = ev.get("duration_s")
    if isinstance(dur, (int, float)) and dur < q.min_duration_s:
        out.append("too_short")
    rms = ev.get("rms_dbfs")
    if isinstance(rms, (int, float)) and rms < q.min_rms_dbfs:
        out.append("too_quiet")
    return tuple(dict.fromkeys(out))


# -- U-3: does the caller's turn so far end in the middle of a number, a date or a time? --------
_NUMBERISH = frozenset({
    "zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
    "nineteen", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    "hundred", "thousand", "double", "triple", "first", "second", "third", "fourth", "fifth",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep",
    "sept", "oct", "nov", "dec", "at", "half", "past", "quarter", "o'clock", "am", "pm",
    "ek", "do", "teen", "char", "chaar", "panch", "paanch", "chhe", "che", "saat", "aath", "nau",
    "das", "sau", "hazaar", "hazar", "baje", "bajay", "sifar",
    "صفر", "ایک", "دو", "تین", "چار", "پانچ", "چھ", "سات", "آٹھ", "نو", "دس", "سو", "ہزار",
    "جنوری", "فروری", "مارچ", "اپریل", "مئی", "جون", "جولائی", "اگست", "ستمبر", "اکتوبر",
    "نومبر", "دسمبر", "بجے", "ساڑھے", "سوا", "پونے",
})  # fmt: skip
_TOKEN = re.compile(r"[\w']+")


def ends_mid_number(text: str) -> bool:
    """True if the last word heard is a digit, a number word, a month or a time word: the
    caller is probably still giving a number, a date or a time (U-3, ADR 0038 §9)."""
    toks = _TOKEN.findall(unicodedata.normalize("NFKC", text or "").casefold())
    if not toks:
        return False
    last = toks[-1]
    return any(ch.isdigit() for ch in last) or last in _NUMBERISH
