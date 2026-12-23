"""T-15 regression on the path of the owner's 2026-12-23 15:39 PKT chat (`746e806a…`): the
red-flag RULES (not the classifier) raised `suspected_cancer` (urgent) and guard B labelled the
message unsafe (health content). The dev DB shows only the urgent notice and no intake row: the
backend serving that test predated the A2 commit (5d95a6f; the image in use now was built at
15:55 PKT). This pins the A2 behaviour on exactly that path, in the four language mixes, for chat
and calls: urgent notice -> "to book a same-day appointment, please verify your identity" ->
(chat) the same-day time behind verification / (call) the identity questions; the intake waits.
Synthetic data only; no model is called (fakes; the rules are the real lexicon)."""

from __future__ import annotations

import psycopg
import pytest

import services.chat.engine as engine_mod
from services.chat.engine import create_conversation
from services.safety.redflag.engine import Route
from services.voice import brain as vb
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import FakeClassifier, FakeInbound, FakeIntent, fake_models
from tests.chat.test_chat_api import _keys, _say, _start

LUMP = {
    "en": "I found a lump in my breast",
    "ur": "میری چھاتی میں گلٹی ہے",
    "roman": "meri breast mein gilti hai",
    "mixed": "Mujhe breast mein ek lump mila hai",
}
SLOT = {"slot_id": "00000000-0000-0000-0000-000000000001", "provider_name": "Dr Test",
        "starts_at": "2031-01-01T10:00:00+05:00",
        "ends_at": "2031-01-01T10:20:00+05:00"}  # fmt: skip


def _models():  # noqa: ANN202
    # the classifier says nothing: the rules alone raise the urgent route, as in the DB
    return fake_models(classifier=FakeClassifier(Route.ROUTINE), inbound=FakeInbound("unsafe"),
                       intent=FakeIntent("other"))  # fmt: skip


def _intake(su, cid) -> list[str]:  # noqa: ANN001
    return [r[0] for r in su.execute(
        "SELECT question FROM intake_answers WHERE conversation_id = %s ORDER BY id",
        (cid,)).fetchall()]  # fmt: skip


@pytest.mark.parametrize("mix", list(LUMP))
def test_chat_rules_urgent_flagged_unverified_offers_verify_same_day(
    api, chat_templates, su, monkeypatch, mix
) -> None:
    monkeypatch.setattr(engine_mod, "free_slots", lambda *a, **k: [SLOT])
    body, h = _start(api, _models())
    out = _say(api, h, LUMP[mix])
    keys = _keys({"messages": out["new_messages"]})
    assert keys == ["safety.urgent_review_notice", "chat.urgent_verify_for_same_day"], keys
    assert out["action"] == "escalated_urgent" and out["ui"] == {"kind": "slots", "slots": [SLOT]}
    assert _intake(su, body["id"]) == ["complaint"]


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    vb.reset_verifier_for_tests()
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


@pytest.mark.parametrize("mix", list(LUMP))
def test_call_rules_urgent_flagged_unverified_goes_to_identity(conn, su, monkeypatch, mix):
    monkeypatch.setattr(vb, "free_slots", lambda *a, **k: [SLOT])
    lang = "ur" if mix in ("ur", "roman") else "en"
    conv, _ = create_conversation(conn, lang, channel="voice")
    b = VoiceBrain(conn, conv, _models())
    b.consent(True, "key", lang)
    turn = b.final(LUMP[mix])
    keys = [u.template_key for u in turn.utterances]
    assert keys == ["safety.urgent_review_notice", "voice.urgent_verify_for_same_day",
                    "voice.identity_ask_id"], keys  # fmt: skip
    assert turn.action == "identity_needed"
    assert _intake(su, b.conv.id) == ["complaint"]
