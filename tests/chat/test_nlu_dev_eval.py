"""The NLU dev evaluation script (ADR 0040 §9) without a model: its examples are consistent, a
perfect model scores zero wrong actions, a wrong one is caught, and faults are not hidden."""

from __future__ import annotations

import json
import uuid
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


def test_no_model_answer_can_narrow_what_the_caller_left_open() -> None:
    """NLU dev runs 2026-12-29: "subah wala", then "the one on Thursday", picked one of two times
    because the model added a detail nobody said. Every option / time / part / day / doctor the
    model could answer, for each example that must be asked back although it names something."""
    from itertools import product

    from services.chat.understanding import ordinal_in
    from services.voice.provider_match import Provider, best_provider

    checked, left = 0, []
    for ex in EXAMPLES:
        if "option" not in ex["want"] or ex["want"]["option"] is not None:
            continue
        opts, docs, text = STATES[ex["state"]].options, STATES[ex["state"]].doctors, ex["text"]
        pid, score = best_provider(text, [Provider(uuid.UUID(d.id), d.name, d.name_ur)
                                          for d in docs])  # fmt: skip
        named = nlu.part_in(text) or nlu.with_parsed_when({}, text, TODAY) or ordinal_in(text)
        if not named:
            left.append(text)  # nothing to check the model against (e.g. "say those again")
            continue
        days = [nlu.DateExpr(), *(nlu.DateExpr("day_of_month", day=x.starts_at.day)
                                  for x in opts)]  # fmt: skip
        times = ["", *(f"{x.starts_at:%H:%M}" for x in opts)]
        for ref, t, part, day, doc in product(
            [None, *(x.ref for x in opts)], times, [None, *nlu.PARTS[1:]], days,
            [None, *(x.provider_id for x in opts)],
        ):  # fmt: skip
            p = {"intent": "choose_option", "confidence": "high", "option_ref": ref, "time": t,
                 "part": part, "date_expr": day, "doctor_id": doc}  # fmt: skip
            o = nlu.outcome_from(p, text, TODAY)
            d = nlu.resolve_doctor((str(pid) if pid else None, score), o, docs)
            prov = d.ref if d.status == "ok" else None
            got = nlu.resolve_reference(o, opts, ordinal=ordinal_in(text), provider_id=prov)
            assert got.status != "ok", (text, p)
            checked += 1
    assert checked > 1000
    # Nothing in the words for code to check: these rest on the model alone (the read-back and the
    # caller's own "yes" still follow).
    assert left == ["say those again please", "دوبارہ بتائیں", "you know, that one"]
