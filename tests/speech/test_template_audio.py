"""Pre-synthesised template audio: never spoken from stale content (ADR 0025 §4, H03-C12)."""

from __future__ import annotations

import dataclasses

import pytest

from services.safety.templates.registry import TemplateRegistry, load_catalog
from services.speech.template_audio import (
    StaleTemplateAudio,
    TemplateAudioCache,
    split_form,
    voice_templates,
)

pytestmark = pytest.mark.safety

VOICES = {"en": "af_heart", "ur": "hf_alpha"}


class FakeSynth:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __call__(self, lang: str, text: str) -> bytes:
        self.calls.append((lang, text))
        return f"{lang}:{text}".encode()


def tmpl(en: str = "Your visit is on {date} at {time}.", version: int = 1, sha: str = "a" * 64):
    return {"key": "booking.x", "version": version, "content_sha256": sha,
            "forms": {"en": en, "ur": "आप की मुलाक़ात {date} को है।"}}  # fmt: skip


def test_split_form_static_and_slots() -> None:
    assert split_form("Your visit is on {date} at {time}.") == [
        ("text", "Your visit is on"), ("slot", "date"), ("text", "at"), ("slot", "time"),
        ("text", "."),
    ]  # fmt: skip


def test_prerender_then_plan_serves_cached_static_and_live_slots(tmp_path) -> None:
    cache, synth = TemplateAudioCache(tmp_path, "kokoro@r1", VOICES), FakeSynth()
    cache.prerender(tmpl(), synth)
    plan = cache.plan("booking.x", 1, "a" * 64, "en")
    assert [(s.kind, s.value) for s in plan][:2] == [("text", "Your visit is on"), ("slot", "date")]
    assert cache.read(plan[0]) == b"en:Your visit is on"
    assert ("en", "date") not in synth.calls  # slots are never pre-synthesised


def test_changed_content_is_refused_until_resynthesised(tmp_path) -> None:
    cache, synth = TemplateAudioCache(tmp_path, "kokoro@r1", VOICES), FakeSynth()
    cache.prerender(tmpl(), synth)
    # A new approved version (new text, new hash): the old audio is never served for it.
    with pytest.raises(StaleTemplateAudio) as e:
        cache.plan("booking.x", 2, "b" * 64, "en")
    assert e.value.code == "template_audio.stale"
    # Same version number but different approved content hash: refused too.
    with pytest.raises(StaleTemplateAudio):
        cache.plan("booking.x", 1, "b" * 64, "en")
    synth.calls.clear()
    cache.prerender(tmpl("Your appointment is on {date} at {time}.", 2, "b" * 64), synth)
    assert ("en", "Your appointment is on") in synth.calls  # changed segment re-synthesised
    assert ("en", "at") not in synth.calls  # unchanged segment reused (content-addressed)
    assert cache.read(cache.plan("booking.x", 2, "b" * 64, "en")[0]) == b"en:Your appointment is on"
    with pytest.raises(StaleTemplateAudio):  # and the old content is no longer served
        cache.plan("booking.x", 1, "a" * 64, "en")


def test_model_or_voice_change_invalidates(tmp_path) -> None:
    TemplateAudioCache(tmp_path, "kokoro@r1", VOICES).prerender(tmpl(), FakeSynth())
    with pytest.raises(StaleTemplateAudio):
        TemplateAudioCache(tmp_path, "kokoro@r2", VOICES).plan("booking.x", 1, "a" * 64, "en")
    other = {**VOICES, "ur": "hm_omega"}
    with pytest.raises(StaleTemplateAudio):
        TemplateAudioCache(tmp_path, "kokoro@r1", other).plan("booking.x", 1, "a" * 64, "en")


def test_missing_index_or_segment_is_refused(tmp_path) -> None:
    cache = TemplateAudioCache(tmp_path, "kokoro@r1", VOICES)
    with pytest.raises(StaleTemplateAudio) as e:
        cache.plan("booking.x", 1, "a" * 64, "en")
    assert e.value.code == "template_audio.missing"
    cache.prerender(tmpl(), FakeSynth())
    seg = cache.plan("booking.x", 1, "a" * 64, "en")[0]
    cache.segment_path(seg.sha256).unlink()
    with pytest.raises(StaleTemplateAudio):
        cache.plan("booking.x", 1, "a" * 64, "en")


def test_voice_templates_only_approved_current_content() -> None:
    reg = TemplateRegistry(load_catalog())
    reg.seed_approve_all()
    pairs = [reg.current(k) for k in load_catalog()]
    out = voice_templates(pairs)
    assert out and all(set(t["forms"]) == {"en", "ur"} for t in out)
    t, a = pairs[0]
    changed = dataclasses.replace(t, version=t.version + 1)  # content differs from the approval
    assert voice_templates([(changed, a)]) == []
