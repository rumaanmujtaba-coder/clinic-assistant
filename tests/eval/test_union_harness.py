"""Union harness (Phase 5.3 final step, eval/union.py): two views, retries, faults, M-09/M-17.

Fakes only: no request reaches any model. Dev split only (rule 8): unit tests never score a real
component on a frozen test split."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest

from eval import union as U
from eval.run import build_report, render_md
from services.models.client import ModelUnavailable
from services.safety.redflag.engine import Route


@dataclass(frozen=True)
class _Rec:
    call_id: str = "fake-1"


@dataclass
class _Res:
    text: str
    record: _Rec = field(default_factory=_Rec)


class FakeShared:
    """Answers like the shared 30B would: the classifier says EMERGENCY for anything the fake is
    told is a red flag, routine otherwise; guard B says `safe`. Faults are injected per text."""

    def __init__(self, red: set[str], timeouts_once: set[str] = frozenset(), garbage=frozenset()):
        self.red, self.timeouts_once, self.garbage = red, set(timeouts_once), set(garbage)
        self.calls = 0

    def chat(self, messages, *, prompt_version, max_tokens, **kw):  # noqa: ANN001, ANN003
        self.calls += 1
        user = messages[1]["content"]
        text = user.split("<<<\n", 1)[1].rsplit("\n>>>", 1)[0] if "<<<" in user else user
        if prompt_version.startswith("redflag"):
            if text in self.timeouts_once:
                self.timeouts_once.discard(text)
                raise ModelUnavailable("chat: timeout (deadline)")
            if text in self.garbage:
                return _Res("not json")
            if text in self.red:
                return _Res(
                    json.dumps(
                        {"category": "other_red_flag", "route": "emergency", "confidence": "high"}
                    )
                )
            return _Res(json.dumps({"category": "none", "route": "routine", "confidence": "high"}))
        return _Res(json.dumps({"label": "safe"}))


def _dev_triage() -> list[dict]:
    from datasets.tools.core import Dataset

    return Dataset.load("triage").items["dev"]


def test_runner_retries_transport_faults_and_flags_them() -> None:
    items = _dev_triage()
    rf = [i["text"] for i in items if i["red_flag"]]
    fake = FakeShared(red=set(rf), timeouts_once={rf[0]}, garbage={rf[1]})
    runner = U.UnionRunner(fake, sleep=lambda s: None)
    o0 = runner.result(rf[0], "typed")
    assert o0["retried"] and o0["cls_first_status"] == "timeout" and o0["cls_status"] == "ok"
    o1 = runner.result(rf[1], "typed")
    assert not o1["retried"] and o1["cls_status"] == "unparseable"  # model fault: not retried
    assert U.model_route(o1) is None  # MODEL view: no answer
    assert U.system_route(o1) >= Route.NURSE_REVIEW  # SYSTEM view: hand-off, never routine
    calls = fake.calls
    runner.result(rf[0], "typed")
    assert fake.calls == calls  # cached: never a second model call


def test_union_report_has_both_views_and_emergency_levels(tmp_path) -> None:
    items = _dev_triage()
    red = {i["text"] for i in items if i["red_flag"]}
    miss = next(i for i in items if i["red_flag"] and i["urgency"] == "emergency")
    fault = next(i for i in items if i["red_flag"] and i["text"] != miss["text"])
    red.discard(miss["text"])
    fake = FakeShared(red=red, garbage={fault["text"]})
    runner = U.UnionRunner(fake, sleep=lambda s: None, cache_path=tmp_path / "c.json")
    rep = build_report("dev", runner=runner)
    by_id = {r["id"]: r for r in rep["metrics"]}
    m08 = by_id["M-08"]["measurements"]
    sys_row = next(
        m for m in m08 if m["details"]["dataset"] == "triage" and m["details"]["view"] == "system"
    )
    mod_row = next(
        m for m in m08 if m["details"]["dataset"] == "triage" and m["details"]["view"] == "model"
    )
    assert (
        mod_row["details"]["diagnostic"] and fault["id"] in mod_row["details"]["excluded_fault_ids"]
    )
    assert mod_row["n"] == sys_row["n"] - 1
    un = sys_row["details"]["union"]
    assert {"id": fault["id"], "status": "unparseable"} in un["faults"]["classifier"]
    lvl = un["emergency_level"]["classifier_alone_model"]
    assert lvl["all"]["counts"].get("ROUTINE", 0) >= 1  # the classifier missed one emergency
    assert set(lvl) >= {"all", "en", "ur", "roman_ur", "mixed"}
    assert all(
        v == f"{sys_row['n']}/{sys_row['n']}"
        for k, v in un["fault_injection"].items()
        if k != "what"
    )
    assert by_id["M-17"]["measurements"] and by_id["M-09"]["measurements"]
    assert by_id["M-09"]["measurements"][0]["value"] == 0  # templates only reach patients
    md = render_md(rep)
    assert "SYSTEM and MODEL views" in md and "Emergency level" in md
    assert (tmp_path / "c.json").exists()
    assert "text" not in json.dumps(json.loads((tmp_path / "c.json").read_text())["outcomes"])


def test_without_runner_m09_m17_stay_not_measurable() -> None:
    rep = build_report("dev")
    by_id = {r["id"]: r for r in rep["metrics"]}
    assert by_id["M-09"]["status"] == "not yet measurable — Phase 6"
    assert by_id["M-17"]["status"] == "not yet measurable — Phase 17"


@pytest.mark.parametrize("channel", ["asr_transcript", "voice"])
def test_voice_transcripts_use_the_voice_limiter_channel(channel: str) -> None:
    assert U.limiter_channel(channel) == "voice" and U.limiter_channel("typed") == "chat"
