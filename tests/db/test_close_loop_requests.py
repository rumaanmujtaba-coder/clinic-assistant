"""scripts.db.close_loop_requests (owner 2026-12-29, ADR 0041 §5): only the REPEATED no-response
staff requests of ended silent calls are closed, each with its own outcome row and audit entry; a
caller's own request, an emergency and a call in progress are never touched; the dry run writes
nothing; refused in production. Synthetic data only."""

from __future__ import annotations

import hashlib

import psycopg
import pytest

from scripts.db.close_loop_requests import Refused, find_repeats, run
from services.chat.engine import create_conversation
from services.voice.brain import VoiceBrain
from tests.chat.fixtures import fake_models

PW = "synthetic-test-password"  # the conftest Factory's synthetic password


@pytest.fixture
def conn(settings, test_db, chat_templates):  # noqa: ANN001, ANN201
    with psycopg.connect(**settings.conn_kwargs("app", test_db), autocommit=True,
                         options="-c search_path=clinic") as c:  # fmt: skip
        yield c


def _call(conn, methods: list[str], *, severity: str = "review", ended: bool = True):  # noqa: ANN001, ANN202
    """A call as the old loop left it: one event + one alert per request."""
    conv, _ = create_conversation(conn, "en", channel="voice")
    b = VoiceBrain(conn, conv, fake_models())
    for m in methods:
        b.event("staff_requested", method=m)
        b.alert("voice_staff_requested", severity, ("voice.staff_requested",))
        conn.execute("SELECT pg_sleep(1.05)")  # requests are seconds apart in a real call
    if ended:
        b.event("call_ended", state="declined")
    return conv


def _alerts(su, conv) -> list:  # noqa: ANN001
    sha = hashlib.sha256(conv.ref.encode()).hexdigest()
    return [r[0] for r in su.execute(
        "SELECT id FROM staff_alerts WHERE session_ref_sha256 = %s ORDER BY created_at",
        (sha,)).fetchall()]  # fmt: skip


def _closed(su, ids) -> tuple[int, int]:  # noqa: ANN001
    return (
        su.execute("SELECT count(*) FROM callback_outcomes WHERE alert_id = ANY(%s) "
                   "AND outcome = 'done'", (ids,)).fetchone()[0],
        su.execute("SELECT count(*) FROM audit_log WHERE action = 'frontdesk.loop_request_closed' "
                   "AND entity_id = ANY(%s)", ([str(i) for i in ids],)).fetchone()[0],
    )  # fmt: skip


def test_only_the_repeats_are_closed_each_audited(su, conn, factory, api) -> None:  # noqa: ANN001
    loop = _call(conn, ["no_response", "no_response", "key", "no_response"])
    others = [_call(conn, ["no_response"]),
              _call(conn, ["no_response", "no_response"], severity="emergency"),
              _call(conn, ["no_response", "no_response"], ended=False)]  # fmt: skip
    ids = _alerts(su, loop)
    want = [ids[1], ids[3]]  # not the first, not the caller's own (key 0)
    mine = {i for c in (loop, *others) for i in _alerts(su, c)}
    assert [r[0] for r in find_repeats(su) if r[0] in mine] == want

    desk = factory.user("front_desk")
    name = su.execute("SELECT username FROM users WHERE id = %s", (desk.id,)).fetchone()[0]
    out: list[str] = []
    asked: list[str] = []
    kw = {"username": name, "reason": "silent-call loop", "deploy_profile": "dev",
          "out": out.append}  # fmt: skip
    assert run(su, apply=False, read_password=lambda p: asked.append(p) or PW, **kw) == 0
    assert asked == [] and _closed(su, list(mine)) == (0, 0) and "dry run" in "\n".join(out)

    hs = {"Authorization": f"Bearer {desk.token}"}
    shown = {i["id"] for i in api.get("/frontdesk/queue", headers=hs).json()}
    assert {str(i) for i in want} <= shown

    with pytest.raises(Refused):
        run(su, apply=True, read_password=lambda _p: "wrong", **kw)
    with pytest.raises(Refused):
        run(su, apply=True, read_password=lambda _p: PW, **{**kw, "deploy_profile": "production"})
    with pytest.raises(Refused):
        run(su, apply=True, read_password=lambda _p: PW, **{**kw, "reason": " "})
    assert _closed(su, list(mine)) == (0, 0)

    assert run(su, apply=True, read_password=lambda _p: PW, **kw) >= 2
    assert _closed(su, want) == (2, 2)
    assert _closed(su, list(mine - set(want))) == (0, 0)
    assert run(su, apply=True, read_password=lambda _p: PW, **kw) == 0  # re-runnable

    shown = {i["id"] for i in api.get("/frontdesk/queue", headers=hs).json()}
    assert not {str(i) for i in want} & shown
    assert {str(ids[0]), str(ids[2])} <= shown


def test_only_a_front_desk_or_clinician_account(su, factory) -> None:  # noqa: ANN001
    admin = factory.user("admin")
    name = su.execute("SELECT username FROM users WHERE id = %s", (admin.id,)).fetchone()[0]
    for who in (name, "nobody-here"):
        with pytest.raises(Refused):
            run(su, username=who, reason="silent-call loop", apply=False, deploy_profile="dev",
                out=lambda _s: None)  # fmt: skip
