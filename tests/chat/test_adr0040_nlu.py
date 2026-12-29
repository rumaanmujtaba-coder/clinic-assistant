"""ADR 0040: natural-language understanding in the chat and the pure rules around it (dates,
references, doctors, masking). The 30B is a FAKE client that returns the JSON a test asks for;
everything after it (parsing, resolution, validation, templates) is the real code.
Synthetic data only; no model is called."""

from __future__ import annotations

import datetime as dt
import json
import re
from types import SimpleNamespace

import psycopg
import pytest

from services.chat import nlu
from services.chat.understanding import clarify_doctor_answer, ordinal_in
from tests.chat.fixtures import fake_models
from tests.voice.test_u_owner_call_findings import _ask, _book, _booked

MON = dt.date(2031, 1, 6)  # a Monday
NONE = {"intent": "other", "confidence": "high", "option": "none", "doctor": "none",
        "specialty": "none", "date": {"kind": "none", "weekday": "none", "day": 0, "month": 0},
        "time": {"hhmm": "", "part": "none"}}  # fmt: skip


class FakeLLM:
    """`answer`: JSON fields over NONE, or a function of the user content the model would see."""

    def __init__(self, **answer) -> None:  # noqa: ANN003
        self.answer, self.seen, self.fail = answer, [], None

    def chat(self, messages, **kw):  # noqa: ANN001, ANN003, ANN201
        content = messages[1]["content"]
        self.seen.append(content)
        if self.fail:
            raise self.fail
        a = {k: v(content) if callable(v) else v for k, v in self.answer.items()}
        return SimpleNamespace(text=json.dumps({**NONE, **a}), record=None)

    def will(self, **answer) -> None:  # noqa: ANN003
        self.answer = answer


def listed(label: str):  # noqa: ANN201
    """The id (O2, D5 ...) of the line with this label, as a perfect model would answer."""

    def find(content: str) -> str:
        return next(m[1] for m in re.finditer(r"^([OD]\d+): (.*)$", content, re.M)
                    if label in m[2])  # fmt: skip

    return find


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _chat(api, llm, lang="en", su=None, patient=None):  # noqa: ANN001, ANN202
    from tests.chat.test_chat_api import _start
    from tests.frontdesk.test_api import _verify

    _body, h = _start(api, fake_models(intent=nlu.NluClassifier(llm)), language=lang)
    if patient is not None:
        h = {**h, "X-Patient-Session": _verify(api, su, patient)}
        r = api.post("/chat/conversations/current/verified", headers=h)
        assert r.status_code == 200, r.text
    return h


# -- pure: dates, references, doctors -------------------------------------------------------------
@pytest.mark.parametrize(("expr", "want"), [
    (("today",), "2031-01-06"), (("tomorrow",), "2031-01-07"),
    (("day_after_tomorrow",), "2031-01-08"), (("weekday", "friday"), "2031-01-10"),
    (("next_weekday", "friday"), "2031-01-10"),  # one phrase never means two dates
    (("weekday", "monday"), "2031-01-13"), (("day_of_month", "none", 26), "2031-01-26"),
    (("day_of_month", "none", 3), "2031-02-03"), (("day_of_month", "none", 31), "2031-01-31"),
    (("day_month", "none", 2, 1), "2032-01-02"), (("day_month", "none", 30, 2), None),
    (("weekday", "none"), None), (("none",), None),
])  # fmt: skip
def test_dates_are_computed_in_code(expr, want) -> None:  # noqa: ANN001
    d, week = nlu.resolve_date(nlu.DateExpr(*expr), MON)
    assert (d.isoformat() if d else None) == want and week is False


def test_a_week_is_a_week() -> None:
    assert nlu.resolve_date(nlu.DateExpr("next_week"), MON) == (dt.date(2031, 1, 13), True)


def _opt(ref: str, hhmm: str, day: int = 8, prov: str = "p1") -> nlu.Option:
    from services.safety.provenance import CLINIC_TZ

    h, m = map(int, hhmm.split(":"))
    return nlu.Option(ref, ref, dt.datetime(2031, 1, day, h, m, tzinfo=CLINIC_TZ), prov)


OPTS = [_opt("a", "09:00"), _opt("b", "10:30"), _opt("c", "10:30", 9, "p2")]


@pytest.mark.parametrize(("kw", "extra", "want"), [
    ({"option_ref": "b"}, {}, ("ok", "b")),
    ({"option_ref": "b", "confidence": "low"}, {}, ("clarify", None)),
    ({"option_ref": "a", "slots": {"time": "10:30"}}, {}, ("clarify", None)),  # disagree
    ({"slots": {"time": "10:30"}}, {}, ("clarify", None)),  # two of them
    ({"slots": {"time": "10:30", "date": "2031-01-09"}}, {}, ("ok", "c")),
    ({"slots": {"time": "15:00"}}, {}, ("clarify", None)),  # none of them
    ({}, {"ordinal": 2}, ("ok", "b")), ({}, {"ordinal": 5}, ("clarify", None)),
    ({"option_ref": "a"}, {"ordinal": 2}, ("clarify", None)),
    ({}, {"provider_id": "p2"}, ("ok", "c")), ({}, {}, ("none", None)),
])  # fmt: skip
def test_references_need_agreement_never_a_guess(kw, extra, want) -> None:  # noqa: ANN001
    o = nlu.NluOutcome("ok", "choose_option", **kw)
    r = nlu.resolve_reference(o, OPTS, **extra)
    assert (r.status, r.ref) == want


@pytest.mark.parametrize("text", ["subah wala", "صبح والا", "the morning one"])
def test_two_morning_times_are_asked_back_whatever_the_model_says(text) -> None:  # noqa: ANN001
    """NLU dev run 2026-12-29: "subah wala" picked one of two morning times (a wrong action)."""
    mon = dt.date(2031, 1, 6)
    for ref in (None, "a", "b"):
        for hhmm in ("", "09:00", "10:30"):
            for part in (None, "morning", "evening"):
                p = {"intent": "choose_option", "confidence": "high", "option_ref": ref,
                     "time": hhmm, "part": part}  # fmt: skip
                o = nlu.outcome_from(p, text, mon)
                assert nlu.resolve_reference(o, OPTS).status == "clarify", p
    one = [_opt("a", "09:00"), _opt("e", "17:00")]
    o = nlu.outcome_from({"intent": "choose_option", "confidence": "high", "option_ref": "a"},
                         text, mon)  # fmt: skip
    assert nlu.resolve_reference(o, one) == nlu.Reference("ok", "a")


@pytest.mark.parametrize(("text", "want"), [
    ("subah wala", "morning"), ("shaam ko", "evening"), ("دوپہر", "afternoon"),
    ("good morning, a doctor please", None), ("morning or evening", None), ("the first", None),
])  # fmt: skip
def test_part_of_the_day_from_the_callers_own_words(text, want) -> None:  # noqa: ANN001
    assert nlu.part_in(text) == want


def test_doctor_resolution_strong_match_or_agreement_else_asked() -> None:
    docs = [nlu.Doctor("p1", "Dr A"), nlu.Doctor("p2", "Dr B")]

    def r(match, model):  # noqa: ANN001, ANN202
        x = nlu.resolve_doctor(match, nlu.NluOutcome("ok", "other", doctor_id=model), docs)
        return x.status, x.ref

    assert r(("p1", 3), None) == ("ok", "p1") and r(("p1", 3), "p2") == ("ok", "p1")
    assert r(("p1", 1), "p1") == ("ok", "p1")
    assert r(("p1", 1), None) == ("clarify", "p1") and r((None, 0), "p2") == ("clarify", "p2")
    assert r(("p1", 1), "p2") == ("clarify", "p1")
    assert r((None, 0), "not-listed") == ("none", None)


@pytest.mark.parametrize(("text", "n"), [
    ("the first one", 1), ("doosra wala", 2), ("تیسرا والا", 3), ("first or second", None),
    ("the 10:30 one", None),
])  # fmt: skip
def test_ordinals(text, n) -> None:  # noqa: ANN001
    assert ordinal_in(text) == n


@pytest.mark.parametrize(("text", "want"), [
    ("yes", "yes"), ("1", "yes"), ("۱", "yes"), ("جی ہاں", "yes"), ("haan ji", "yes"),
    ("no", "no"), ("2", "no"), ("نہیں", "no"), ("the tall one", None),
])  # fmt: skip
def test_did_you_mean_answers_are_parsed_in_code(text, want) -> None:  # noqa: ANN001
    assert clarify_doctor_answer(text) == want


def test_long_numbers_never_reach_the_model_and_unknown_ids_are_dropped() -> None:
    state = nlu.CallState(options=(nlu.Option("ref-1", "one"),))
    seen = nlu.user_content("my number is 0300 1234567, ۱۲۳۴۵۶۷", MON, state)
    assert "1234567" not in seen and "۱۲۳۴۵" not in seen and seen.count("[number]") == 2
    p = nlu.parse(json.dumps({**NONE, "option": "O7", "doctor": "D3"}), state)
    assert "option_ref" not in p and "doctor_id" not in p
    assert nlu.parse(json.dumps({**NONE, "intent": "delete_everything"}), state) is None
    assert nlu.parse("not json", state) is None


# -- the chat --------------------------------------------------------------------------------------
@pytest.mark.parametrize(("lang", "said"), [
    ("en", "cancel the one at 9:20"), ("ur", "دوسرا والا"), ("en", "doosra wala please"),
])  # fmt: skip
def test_a_described_appointment_gets_its_read_back_and_only_yes_cancels(
        api, chat_templates, su, world, conn, lang, said) -> None:  # noqa: ANN001  # fmt: skip
    ids = _book(conn, world, 0, [0, 1, 2])
    llm = FakeLLM(intent="cancel_appointment")
    h = _chat(api, llm, lang, su, world.patients[0])
    out, keys = _ask(api, h, "cancel my appointment")
    assert keys == ["chat.appointment_choose"]
    llm.will(intent="choose_option", option=listed("09:20"))
    out, keys = _ask(api, h, said)
    assert keys == ["chat.cancel_confirm"], out["action"]
    assert out["ui"]["appointment"]["appointment_id"] == ids[1]
    # a "yes" only the model heard never confirms: asked again, nothing cancelled
    llm.will(intent="confirm")
    out, keys = _ask(api, h, "make it so")
    assert keys == ["chat.cancel_confirm"] and _booked(su, world.patients[0][0]) == 3
    out, keys = _ask(api, h, "yes" if lang == "en" else "جی ہاں")  # parsed in code
    assert keys == ["chat.appointment_cancelled"] and _booked(su, world.patients[0][0]) == 2


def test_an_unclear_reference_asks_which_one(api, chat_templates, su, world, conn) -> None:  # noqa: ANN001
    _book(conn, world, 0, [0, 1])
    llm = FakeLLM(intent="cancel_appointment")
    h = _chat(api, llm, "en", su, world.patients[0])
    _ask(api, h, "cancel my appointment")
    llm.will(intent="choose_option", option="O1", confidence="low")
    out, keys = _ask(api, h, "you know, that one")
    assert keys == ["chat.clarify_option"] and out["action"] == "clarify_option"
    assert len(out["ui"]["appointments"]) == 2  # the choices are still there
    _out, keys = _ask(api, h, "1")
    assert keys == ["chat.cancel_confirm"]


@pytest.fixture
def khattak(su, world):  # noqa: ANN001, ANN201
    """One doctor with a name no other test provider shares, with free times."""
    pid = su.execute(
        "INSERT INTO providers (display_name, display_name_ur, specialty) VALUES "
        "('Dr Zubaida Khattak', 'ڈاکٹر زبیدہ خٹک', %s) RETURNING id", (world.specialty,),
    ).fetchone()[0]  # fmt: skip
    su.execute("INSERT INTO slots (provider_id, starts_at, ends_at) SELECT %s, starts_at, ends_at "
               "FROM slots WHERE id = ANY(%s)", (pid, world.slots[:3]))  # fmt: skip
    yield str(pid)
    su.execute("UPDATE providers SET active = false WHERE id = %s", (pid,))


@pytest.fixture
def many_doctors(su, world):  # noqa: ANN001, ANN201
    """More active doctors than fit in the prompt, all before "Dr Zubaida" in the alphabet."""
    ids = [su.execute(
        "INSERT INTO providers (display_name, specialty) VALUES (%s, %s) RETURNING id",
        (f"Dr Aamna Mirza{i:03d}", world.specialty)).fetchone()[0]
        for i in range(nlu.MAX_DOCTORS + 5)]  # fmt: skip
    yield
    su.execute("UPDATE providers SET active = false WHERE id = ANY(%s)", (ids,))


def test_a_doctor_late_in_the_alphabet_still_reaches_the_model(
        api, chat_templates, world, khattak, many_doctors) -> None:  # noqa: ANN001  # fmt: skip
    llm = FakeLLM(intent="book_appointment", doctor=listed("Dr Zubaida Khattak"))
    h = _chat(api, llm)
    _out, keys = _ask(api, h, "book me with doctor zebra cut tack")
    assert keys == ["chat.clarify_doctor"]


@pytest.mark.parametrize(("answer", "only_that_doctor"), [("1", True), ("2", False)])
def test_a_doubtful_doctor_is_asked_back(api, chat_templates, world, khattak, answer,
                                         only_that_doctor) -> None:  # noqa: ANN001  # fmt: skip
    llm = FakeLLM(intent="book_appointment", doctor=listed("Dr Zubaida Khattak"))
    h = _chat(api, llm)
    out, keys = _ask(api, h, "book me with doctor zebra cut tack")  # misheard: only the model
    assert keys == ["chat.clarify_doctor"]
    assert out["ui"] == {"kind": "doctor_confirm", "doctor": "Dr Zubaida Khattak",
                         "options": ["1", "2"]}  # fmt: skip
    out, _keys = _ask(api, h, answer)
    assert out["action"] == f"clarify_doctor_{'yes' if answer == '1' else 'no'}" or out["ui"]
    if only_that_doctor:
        names = {s["provider_name"] for s in out["ui"]["slots"]}
        assert names == {"Dr Zubaida Khattak"}


def test_a_clear_doctor_name_is_not_asked_back(api, chat_templates, world, khattak) -> None:  # noqa: ANN001
    h = _chat(api, FakeLLM(intent="book_appointment"))
    out, keys = _ask(api, h, "book with Dr Zubaida Khattak")
    assert keys == ["chat.slots_offered"]
    assert {s["provider_name"] for s in out["ui"]["slots"]} == {"Dr Zubaida Khattak"}


def test_an_impossible_day_is_asked_back(api, chat_templates, world) -> None:  # noqa: ANN001
    date = {"kind": "day_month", "weekday": "none", "day": 30, "month": 2}
    h = _chat(api, FakeLLM(intent="book_appointment", date=date))
    _out, keys = _ask(api, h, "book me on that day")
    assert keys == ["chat.clarify_day"]


@pytest.mark.parametrize("lang", ["en", "ur"])
def test_out_of_scope_twice_then_a_person(api, chat_templates, lang) -> None:  # noqa: ANN001
    h = _chat(api, FakeLLM(intent="out_of_scope"), lang)
    said = "who will win the cricket" if lang == "en" else "آج موسم کیسا ہے"
    got = [_ask(api, h, said)[1] for _ in range(3)]
    assert got == [["chat.out_of_scope"], ["chat.out_of_scope"], ["safety.handoff_offer"]]


def test_abuse_is_warned_once_then_staff(api, chat_templates, factory) -> None:  # noqa: ANN001
    h = _chat(api, FakeLLM(intent="abusive"))
    out, keys = _ask(api, h, "you are useless")
    assert keys == ["chat.abuse_warning"]
    out, keys = _ask(api, h, "you are useless")
    assert out["action"] == "abuse_handoff" and "chat.abuse_warning" not in keys


def test_a_red_flag_beats_whatever_the_understanding_says(api, chat_templates) -> None:  # noqa: ANN001
    h = _chat(api, FakeLLM(intent="out_of_scope"))
    out, keys = _ask(api, h, "I have crushing chest pain and I am sweating")
    assert out["action"] == "escalated" and "chat.out_of_scope" not in keys


def test_understanding_down_is_a_hand_off_and_buttons_still_work(api, chat_templates, su, world,
                                                                 conn) -> None:  # noqa: ANN001  # fmt: skip
    _book(conn, world, 0, [0, 1])
    llm = FakeLLM(intent="cancel_appointment")
    h = _chat(api, llm, "en", su, world.patients[0])
    _ask(api, h, "cancel my appointment")
    llm.fail = TimeoutError("read timeout")
    _out, keys = _ask(api, h, "1")  # a button needs no model
    assert keys == ["chat.cancel_confirm"]
    out, _keys = _ask(api, h, "hmm the other thing")
    assert out["action"] == "handoff" and _booked(su, world.patients[0][0]) == 2


def test_doctor_question_not_approved_offers_times_without_a_doctor(api, chat_templates, world,
                                                                   khattak, monkeypatch) -> None:  # noqa: ANN001  # fmt: skip
    """Guard B refused chat.clarify_doctor: until it is approved, times with any doctor."""
    from services.chat.engine import ChatEngine

    monkeypatch.setattr(ChatEngine, "_send_clarify_doctor", lambda *a, **k: False)
    h = _chat(api, FakeLLM(intent="book_appointment", doctor=listed("Dr Zubaida Khattak")))
    out, keys = _ask(api, h, "book me with doctor zebra cut tack")
    assert keys == ["chat.slots_offered"] and out["ui"]["kind"] == "slots"
