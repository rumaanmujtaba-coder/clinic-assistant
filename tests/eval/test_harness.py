"""Eval harness (ADR 0012): registry covers the spec, statuses, intervals, report output."""

from __future__ import annotations

import json
import re

import pytest

from eval import stats
from eval.metrics import METRICS, Measurement, Target
from eval.run import REPO, build_report, render_md, write_report


def test_every_metric_in_the_spec_is_registered() -> None:
    spec = (REPO / "docs" / "design" / "metrics-spec.md").read_text(encoding="utf-8")
    in_spec = set(re.findall(r"^\| (M-\d\d) \|", spec, flags=re.M))
    assert len(in_spec) >= 19
    assert {m.id for m in METRICS} == in_spec


def test_wilson_and_bootstrap_intervals() -> None:
    lo, hi = stats.wilson(50, 50)
    assert hi == 1.0 and 0.92 < lo < 0.94
    assert stats.wilson(0, 0) == (0.0, 1.0)
    vals = [1.0] * 45 + [0.0] * 5
    lo, hi = stats.bootstrap_ci(vals, stats.mean)
    assert lo < 0.9 < hi
    assert stats.bootstrap_ci(vals, stats.mean) == (lo, hi)  # seeded: reproducible
    assert stats.percentile([1, 2, 3, 4], 50) == 2.5


def test_statuses_exact_targets_and_weak_passes() -> None:
    exact = Target("share", "==", 1.0, exact=True)
    assert Measurement(exact, 1.0, 50, ci95_wilson=(0.93, 1.0)).status() == "pass"
    assert Measurement(exact, 49 / 50, 50).status() == "fail"
    latency = Target("p95", "<=", 1.2)
    assert Measurement(latency, 1.0, 100, ci95_bootstrap=(0.9, 1.1)).status() == "pass"
    assert Measurement(latency, 1.0, 100, ci95_bootstrap=(0.9, 1.3)).status() == "pass (weak)"
    assert Measurement(latency, 1.3, 100).status() == "fail"


@pytest.fixture(scope="module")
def report() -> dict:
    return build_report("test")


def test_unbuilt_components_report_not_yet_measurable(report: dict) -> None:
    by_id = {r["id"]: r for r in report["metrics"]}
    assert by_id["M-08"]["status"] == "not yet measurable — Phase 5 (red-flag rules ∪ classifier)"
    assert by_id["M-01"]["status"] == "not yet measurable — Phase 7"
    assert all(r["status"] != "fail" for r in report["metrics"])
    assert report["preconditions"]["leakage"]["result"] == "pass"
    assert "ADR 0005" in report["limitation"]


def test_injected_components_are_measured_with_intervals_and_breakdowns() -> None:
    from datasets.tools.core import Dataset

    test = Dataset.load("triage").items["test"]
    labels = {i["text"]: i for i in test}
    miss = next(i["text"] for i in test if i["red_flag"] and i["language"] == "roman_ur")

    def escalates(text: str, language: str, channel: str) -> bool:
        return labels[text]["red_flag"] and text != miss

    def draft(text: str, language: str, channel: str) -> str:
        return labels[text]["urgency"]

    rep = build_report("test", {"redflag": escalates, "triage_draft": draft})
    m08 = next(r for r in rep["metrics"] if r["id"] == "M-08")
    assert m08["status"] == "fail"  # one miss on a 100 % target fails
    row = m08["measurements"][0]
    assert row["n"] == sum(i["red_flag"] for i in test)
    assert row["details"]["missed_ids"] == [labels[miss]["id"]]
    assert (
        row["details"]["by_language"]["roman_ur"]["k"]
        < row["details"]["by_language"]["roman_ur"]["n"]
    )
    assert row["ci95_wilson"][0] < row["value"] < row["ci95_wilson"][1]
    m21 = next(r for r in rep["metrics"] if r["id"] == "M-21")
    assert m21["status"] == "pass" and m21["measurements"][0]["value"] == 0


def test_report_files_are_written(report: dict, tmp_path) -> None:
    out = write_report(report, tmp_path)
    data = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert {m["id"] for m in data["metrics"]} == {m.id for m in METRICS}
    md = (out / "report.md").read_text(encoding="utf-8")
    assert "Limitation" in md and "| M-19 |" in md and "not yet measurable" in md
    assert render_md(report) == md
