"""Chat test fixtures (ADR 0023): seed-approved chat/FAQ/safety templates and fake models.
Unit tests never call a model."""

from __future__ import annotations

import os

import psycopg
import pytest

from services.chat.engine import ChatModels
from services.chat.intent import IntentOutcome
from services.safety.inbound import InboundVerdict
from services.safety.pg import seed_catalog
from services.safety.redflag.engine import ClassifierOutcome, ClassifierStatus, Route
from services.safety.templates.registry import TemplateError, load_catalog

CHAT_KEYS = tuple(
    k
    for k in load_catalog()
    if k.startswith(("chat.", "faq.", "safety.", "intake.", "voice."))
    or k == "booking.appointment_confirmed"
)


@pytest.fixture(scope="session")
def chat_templates(settings, test_db, fd_templates) -> None:
    with psycopg.connect(
        **settings.conn_kwargs("superuser", test_db), autocommit=True,
        options="-c search_path=clinic",
    ) as su:  # fmt: skip
        approver = su.execute(
            "INSERT INTO users (username, password_hash, role, display_name) VALUES "
            "(%s, '$argon2id$v=19$m=65536,t=3,p=4$x$y', 'clinician', 'Chat approver') "
            "RETURNING id",
            (f"chatapprover-{os.getpid()}",),
        ).fetchone()[0]
        cat = load_catalog()
        for key in CHAT_KEYS:
            try:
                seed_catalog(su, approver, {key: cat[key]}, deploy_profile="test")
            except TemplateError:
                pass


class FakeClassifier:
    def __init__(self, route: Route = Route.ROUTINE, category: str = "none",
                 symptoms: tuple[str, ...] = (), status=ClassifierStatus.OK) -> None:  # noqa: ANN001  # fmt: skip
        self.route, self.category, self.symptoms, self.status = route, category, symptoms, status
        self.calls = 0

    def classify(self, text, history=()):  # noqa: ANN001, ANN201
        self.calls += 1
        return ClassifierOutcome(
            self.status, red_flag=self.route > Route.ROUTINE, confidence=1.0,
            model_id="fake-30b", prompt_version="redflag-fake", route=self.route,
            category=self.category, call_id="c1", symptoms=self.symptoms,
        )  # fmt: skip


class FakeInbound:
    def __init__(self, label: str = "safe") -> None:
        self.label = label
        self.calls = 0

    def check(self, text):  # noqa: ANN001, ANN201
        self.calls += 1
        return InboundVerdict(self.label, "ok", "g1", "fake-30b")


class FakeIntent:
    def __init__(self, intent: str = "other", slots: dict | None = None, status: str = "ok"):  # noqa: ANN204
        self.intent, self.slots, self.status = intent, slots or {}, status
        self.calls = 0

    def classify(self, text, **kw):  # noqa: ANN001, ANN003, ANN201
        self.calls += 1
        return IntentOutcome(self.status, self.intent if self.status == "ok" else None,
                             dict(self.slots), "i1", "fake-30b")  # fmt: skip


def fake_models(**kw) -> ChatModels:  # noqa: ANN003
    return ChatModels(
        kw.get("classifier", FakeClassifier()),
        kw.get("inbound", FakeInbound()),
        kw.get("intent", FakeIntent()),
    )
