"""Pre-synthesised audio for approved templates (ADR 0025 §4; latency-budget.md lever 5).

At approval/build time every approved template's TTS form (EN + UR) is split into static text
and {slot} placeholders. Each static segment is synthesised once and stored under the sha256 of
everything that determines its sound (render version, TTS model revision, voice, language, text).
A per-template index records which approved content (key, version, content_sha256) the audio was
rendered from.

At runtime `plan()` returns the cached static segments and the slot names to synthesise live
(dates, times, names: system data, already type-validated by the outbound gate). It refuses
(`StaleTemplateAudio`) unless the index matches EXACTLY the approved content the gate is about to
deliver: a template whose approved content changed is never spoken from old audio; it must be
re-synthesised (`prerender`). Pure Python: the synthesiser is passed in.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

RENDER_VERSION = "tts-render-v1"  # bump when segmenting or synthesis parameters change
_SLOT = re.compile(r"\{([a-z0-9_]+)\}")


class StaleTemplateAudio(LookupError):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code


@dataclass(frozen=True)
class Segment:
    kind: str  # text | slot
    value: str  # the static text, or the slot name
    sha256: str | None = None  # text segments: audio content address


def split_form(tts_form: str) -> list[tuple[str, str]]:
    """'Your visit is {date} at {time}.' -> [(text, 'Your visit is'), (slot, 'date'), ...].
    Whitespace around slots is dropped (each segment is synthesised as its own phrase)."""
    out: list[tuple[str, str]] = []
    pos = 0
    for m in _SLOT.finditer(tts_form):
        text = " ".join(tts_form[pos : m.start()].split())
        if text:
            out.append(("text", text))
        out.append(("slot", m.group(1)))
        pos = m.end()
    tail = " ".join(tts_form[pos:].split())
    if tail:
        out.append(("text", tail))
    return out


def _safe_name(key: str) -> str:
    if not re.fullmatch(r"[a-z0-9_.]+", key):
        raise ValueError(f"bad template key {key!r}")
    return key


class TemplateAudioCache:
    def __init__(self, root: Path, model_id: str, voices: dict[str, str]) -> None:
        self.root = Path(root)
        self.model_id = model_id  # repo@revision of the TTS model
        self.voices = dict(voices)  # language -> voice
        (self.root / "segments").mkdir(parents=True, exist_ok=True)
        (self.root / "index").mkdir(parents=True, exist_ok=True)

    def segment_sha256(self, language: str, text: str) -> str:
        blob = json.dumps(
            [RENDER_VERSION, self.model_id, self.voices[language], language, text],
            ensure_ascii=False,
        )
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def segment_path(self, sha: str) -> Path:
        return self.root / "segments" / f"{sha}.pcm"

    def _index_path(self, key: str) -> Path:
        return self.root / "index" / f"{_safe_name(key)}.json"

    def prerender(
        self,
        template: dict,
        synth: Callable[[str, str], bytes],
    ) -> dict:
        """template = {key, version, content_sha256, forms: {lang: tts_form}} of an APPROVED,
        current version (the caller reads it from the template store). Synthesises every missing
        static segment, then atomically replaces the index. Returns counts."""
        key, langs = template["key"], {}
        made = reused = 0
        for lang, form in sorted(template["forms"].items()):
            if lang not in self.voices:
                raise ValueError(f"no voice for language {lang!r}")
            segs = []
            for kind, value in split_form(form):
                if kind == "slot":
                    segs.append({"kind": "slot", "value": value})
                    continue
                sha = self.segment_sha256(lang, value)
                path = self.segment_path(sha)
                if path.exists():
                    reused += 1
                else:
                    pcm = synth(lang, value)
                    if not pcm:
                        raise RuntimeError(f"empty audio for {key}/{lang}")
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(pcm)
                    os.replace(tmp, path)
                    made += 1
                segs.append({"kind": "text", "value": value, "sha256": sha})
            langs[lang] = segs
        index = {
            "key": key,
            "version": template["version"],
            "content_sha256": template["content_sha256"],
            "model_id": self.model_id,
            "voices": self.voices,
            "render_version": RENDER_VERSION,
            "languages": langs,
        }
        tmp = self._index_path(key).with_suffix(".tmp")
        tmp.write_text(json.dumps(index, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        os.replace(tmp, self._index_path(key))
        return {"key": key, "synthesised": made, "reused": reused}

    def plan(self, key: str, version: int, content_sha256: str, language: str) -> list[Segment]:
        """Cached segments for exactly this approved content, or StaleTemplateAudio."""
        path = self._index_path(key)
        if not path.exists():
            raise StaleTemplateAudio("template_audio.missing", key)
        idx = json.loads(path.read_text(encoding="utf-8"))
        if idx["version"] != version or idx["content_sha256"] != content_sha256:
            raise StaleTemplateAudio("template_audio.stale", f"{key}: approved content changed")
        if (
            idx["model_id"] != self.model_id
            or idx["render_version"] != RENDER_VERSION
            or idx["voices"] != self.voices
        ):
            raise StaleTemplateAudio("template_audio.stale", f"{key}: model/voice/render changed")
        if language not in idx["languages"]:
            raise StaleTemplateAudio("template_audio.missing", f"{key}/{language}")
        out = []
        for s in idx["languages"][language]:
            if s["kind"] == "text":
                if s["sha256"] != self.segment_sha256(language, s["value"]):
                    raise StaleTemplateAudio("template_audio.stale", f"{key}: segment hash")
                if not self.segment_path(s["sha256"]).exists():
                    raise StaleTemplateAudio("template_audio.missing", f"{key}: segment file")
            out.append(Segment(s["kind"], s["value"], s.get("sha256")))
        return out

    def read(self, seg: Segment) -> bytes:
        if seg.kind != "text" or seg.sha256 is None:
            raise ValueError("only text segments are cached")
        return self.segment_path(seg.sha256).read_bytes()


def voice_templates(templates: list) -> list[dict]:
    """(TemplateVersion, Approval) pairs -> prerender inputs. Only voice-channel templates whose
    approval is for exactly this content; the TTS form of every language."""
    out = []
    for t, approval in templates:
        if "voice" not in t.channels or approval.content_sha256 != t.content_sha256:
            continue
        out.append(
            {
                "key": t.key,
                "version": t.version,
                "content_sha256": t.content_sha256,
                "forms": {lang: f.tts for lang, f in sorted(t.forms.items())},
            }
        )
    return out
