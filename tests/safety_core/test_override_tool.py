"""Override CLI pieces (ADR 0018 §8): interactive only, the approver's own password, checker id.
No model is called."""

from __future__ import annotations

import psycopg
import pytest

from services.approval_tool import override as O


def test_cli_refuses_without_a_terminal(monkeypatch) -> None:  # noqa: ANN001
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive only"):
        O.main(["--key", "safety.emergency_advice", "--approver", "anyone"])


def test_checker_id_pins_detector_and_formulary() -> None:
    cid = O.checker_id()
    assert cid.startswith("services.safety.detectors@") and len(cid.split("@")[1]) == 16
    assert O.checker_id() == cid


def test_password_session_needs_own_password_and_clinician_role(su: psycopg.Connection) -> None:
    from services.api.security import hash_password

    for name, role in (("ovr-cli-clin", "clinician"), ("ovr-cli-nurse", "nurse")):
        su.execute(
            "INSERT INTO clinic.users (username, display_name, role, password_hash) "
            "VALUES (%s, 'Synthetic', %s, %s) ON CONFLICT (username) DO NOTHING",
            (name, role, hash_password("right-synthetic-pw")),  # pragma: allowlist secret
        )
    with pytest.raises(SystemExit, match="authentication failed"):
        O.password_session(su, "ovr-cli-clin", lambda _p: "wrong")
    with pytest.raises(SystemExit, match="authentication failed"):
        O.password_session(su, "ovr-cli-nurse", lambda _p: "right-synthetic-pw")
    token, sid = O.password_session(su, "ovr-cli-clin", lambda _p: "right-synthetic-pw")
    role = su.execute("SELECT (clinic.actor_from_session(%s)).role", (token,)).fetchone()[0]
    assert role == "clinician"
    su.execute("UPDATE clinic.auth_sessions SET revoked_at = now() WHERE id = %s", (sid,))


def test_add_clinician_is_interactive_only(monkeypatch) -> None:  # noqa: ANN001
    from scripts.db import add_clinician

    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit, match="interactive only"):
        add_clinician.main(["--username", "x-user", "--display-name", "X"])


def test_override_listing_is_in_the_safety_case_and_the_eval_report() -> None:
    from eval.run import REPO, build_report, render_md
    from scripts.audit.list_template_overrides import BEGIN, END

    case = (REPO / "docs/safety/safety-case.md").read_text("utf-8")
    assert BEGIN in case and END in case and "list_template_overrides" in case
    listing = {"status": "listed", "db": "x", "items": []}
    md = render_md(build_report("dev", overrides=listing))
    assert "## Template guard overrides" in md and "No template guard overrides recorded" in md
    down = {"status": "unavailable", "db": "x", "error": "OperationalError", "items": []}
    assert "UNAVAILABLE" in render_md(build_report("dev", overrides=down))


def test_override_listing_counts_only_currently_approved_versions() -> None:
    """A withdrawn (or superseded) version keeps its approval basis on record but is not counted
    as approved (owner request 2026-12-07)."""
    from scripts.audit.list_template_overrides import render_md, summary_line

    def item(version: int, state: str, basis: str) -> dict:
        return {"key": "k", "version": version, "state": state, "approval_basis": basis,
                "content_sha256": "0" * 64, "guard_model_id": "m", "guard_verdict": "unsafe",
                "deterministic_result": "pass", "deterministic_checker": "c",
                "override_valid": state == "approved", "withdrawal": None,
                "approvers": []}  # fmt: skip

    two = "guard_override_two_person"
    one = "guard_override_single_owner"
    items = [item(2, "withdrawn", two), item(3, "approved", one)]
    assert summary_line(items) == (
        "2 template versions with overrides; 1 currently approved; 1 withdrawn."
    )
    assert summary_line([item(1, "superseded", two), item(2, "withdrawn", two),
                         item(3, "approved", one), item(4, "draft", None)]) == (
        "4 template versions with overrides; 1 currently approved; 1 withdrawn; "
        "1 superseded; 1 draft."
    )  # fmt: skip
    assert summary_line([item(2, "withdrawn", two)]) == (
        "1 template version with overrides; 0 currently approved; 1 withdrawn."
    )
    md = render_md({"status": "listed", "db": "x", "items": items})
    assert md.endswith("2 template versions with overrides; 1 currently approved; 1 withdrawn.")
    assert "approved through one" not in md
