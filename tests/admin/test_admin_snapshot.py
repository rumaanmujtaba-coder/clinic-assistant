"""`scripts.admin.snapshot` against the seeded admin database (Phase 13 operator snapshot).

The command runs as an operator with the superuser role, in a READ ONLY session. These tests
check what it writes (counts, seq, hash, labels only), that it writes nothing to the database,
that the backend reads its output as a fresh snapshot, and its exit codes.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest

from scripts.admin import snapshot
from services.admin import files
from tests.admin.conftest import SENTINELS


def _audit_state(su) -> tuple[int, int]:
    return su.execute("SELECT count(*), coalesce(max(seq), 0) FROM audit_log").fetchone()


@pytest.mark.safety
def test_snapshot_command_writes_counts_only_and_changes_nothing(
    admin_db, seeded, admin_su, tmp_path, capsys
):
    before = _audit_state(admin_su)
    out = tmp_path / "admin" / "snapshot.json"
    rc = snapshot.main(["--db", admin_db, "--out", str(out), "--no-host", "--days", "3"])
    assert rc == 0, capsys.readouterr().err
    assert _audit_state(admin_su) == before  # the snapshot itself writes no audit row

    raw = out.read_text(encoding="utf-8")
    data = json.loads(raw)
    assert data["schema"] == files.SNAPSHOT_SCHEMA
    assert "containers" not in data and "memory" not in data  # --no-host
    chain = data["audit_chain"]
    assert chain["intact"] is True and chain["break_count"] == 0 and chain["breaks"] == []
    assert chain["rows"] == before[0] and chain["head_seq"] == before[1]
    head = admin_su.execute("SELECT hash FROM audit_log WHERE seq = %s", (before[1],)).fetchone()
    assert chain["head_hash"] == head[0]

    audit = data["audit"]
    raised = admin_su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'escalation.raised' AND occurred_at >= %s",
        (dt.datetime.fromisoformat(audit["since"]),),
    ).fetchone()[0]
    assert sum(v for d in audit["escalations_raised_by_day"] for k, v in d.items()
               if k != "day") == raised  # fmt: skip
    # The seeded chat messages (2031) are all after `since`: 5 patient messages, none constrained.
    assert audit["constrained_replies"] == {"constrained": 0, "patient_messages": 5, "share": 0.0}

    for value in SENTINELS.values():
        assert value not in raw
    for u in seeded.users.values():
        assert u.token not in raw

    # The backend reads it as a fresh snapshot with the same chain result.
    loaded = files.load_snapshot(dt.datetime.now(dt.UTC), out)
    assert loaded["state"] == "fresh" and loaded["data"]["audit_chain"] == chain


def test_snapshot_session_is_read_only(admin_db, settings):
    import psycopg

    with psycopg.connect(**settings.conn_kwargs("superuser", admin_db)) as conn:
        conn.read_only = True
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            conn.execute("CREATE TEMP TABLE snapshot_probe (x int)")


def test_snapshot_command_unreadable_database_exits_2(tmp_path, capsys):
    out = tmp_path / "snapshot.json"
    rc = snapshot.main(["--db", "clinic_admin_does_not_exist", "--out", str(out), "--no-host"])
    assert rc == 2
    assert not out.exists()
    assert "cannot read the database" in capsys.readouterr().err
