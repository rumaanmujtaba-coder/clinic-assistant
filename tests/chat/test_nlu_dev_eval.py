"""The NLU dev evaluation script (ADR 0040 §9) without a model: its examples are consistent, a
perfect model scores zero wrong actions, a wrong one is caught, and faults are not hidden."""

from __future__ import annotations

import json
from types import SimpleNamespace

from eval.shared.nlu_dev_eval import run_example, summarise
from eval.shared.nlu_dev_examples import DOCTORS, EXAMPLES, STATES, TODAY
from services.chat import nlu
from tests.chat.test_adr0040_nlu import NONE


class Oracle:
    """Answers with the expected values of the example it is given."""

    def __init__(self, ex: dict, **override) -> None:  # noqa: ANN003
        self.ex, self.override = ex, override

    def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN201
        w, state = self.ex["want"], STATES[self.ex["state"]]
        a = {**NONE, "intent": w["intent"][0]}
        if w.get("option"):
            a["option"] = f"O{[o.ref for o in state.options].index(w['option']) + 1}"
        if w.get("doctor"):
            a["doctor"] = f"D{list(DOCTORS).index(w['doctor']) + 1}"
        if w.get("date"):
            m, d = map(int, w["date"].split("-")[1:])
            a["date"] = {"kind": "day_month", "weekday": "none", "day": d, "month": m}
        if w.get("time"):
            a["time"] = {"hhmm": w["time"], "part": "none"}
        return SimpleNamespace(text=json.dumps({**a, **self.override}), record=None)


def test_examples_are_well_formed_in_all_four_language_mixes() -> None:
    assert {e["lang"] for e in EXAMPLES} == {"en", "ur", "roman_ur", "mixed"}
    assert len({e["text"] for e in EXAMPLES}) == len(EXAMPLES)
    for e in EXAMPLES:
        assert set(e["want"]["intent"]) <= set(nlu.NLU_INTENTS), e
        assert e["want"].get("doctor") in {None, *DOCTORS}
        if e["want"].get("option"):
            assert e["want"]["option"] in {o.ref for o in STATES[e["state"]].options}


def test_a_perfect_model_never_acts_wrongly() -> None:
    rows = [run_example(nlu.NluClassifier(Oracle(e)), e) for e in EXAMPLES]
    assert [(r["text"], r["wrong"]) for r in rows if r["wrong"]] == []
    assert [r["text"] for r in rows if not r["intent_ok"]] == []
    print([(r["text"], r["asked"]) for r in rows if r["asked"]])
    assert summarise(rows)["examples:all"]["wrong_actions"] == f"0/{len(EXAMPLES)}"


def test_a_wrong_pick_and_a_fault_are_reported() -> None:
    ex = {"state": "slots", "lang": "en", "text": "that one",
          "want": {"intent": ("choose_option",), "option": "s1"}}  # fmt: skip
    bad = run_example(nlu.NluClassifier(Oracle(ex, option="O2")), ex)
    assert bad["wrong"] == ["option"]

    class Down:
        def chat(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
            raise TimeoutError("read timeout")

    down = run_example(nlu.NluClassifier(Down()), ex)
    s = summarise([bad, down])["examples:all"]
    assert s["faults"] == 1 and s["wrong_actions"] == "1/1"
    assert TODAY.isoformat() == "2026-12-01"
