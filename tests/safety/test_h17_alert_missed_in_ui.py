"""Safety placeholders for H17: A safety alert is missed or misread in the UI.

See docs/safety/hazard-log.md. Each test verifies one control. Placeholders are
skipped until the phase that implements the control; then the skip is removed and the
test is written. NEVER weaken a safety test to make it pass (CLAUDE.md rule 7)."""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.safety

WEB_SRC = Path(__file__).resolve().parents[2] / "apps" / "web" / "src"
TOKENS = WEB_SRC / "theme" / "tokens.css"  # defines the tokens (the only other allowed file)
REDFLAG_CSS = WEB_SRC / "components" / "alerts" / "redflag.css"  # the only stylesheet using them
# Only these components may reference the red-flag classes defined in redflag.css.
REDFLAG_CLASS_USERS = {
    WEB_SRC / "components" / "alerts" / "RedFlagBanner.tsx",
    WEB_SRC / "components" / "StatusBadge.tsx",  # the "⚠ Red flag" badge (tone "redflag")
}
REDFLAG_TOKEN = re.compile(r"--color-(?:on-)?redflag")
REDFLAG_CLASS = re.compile(r"redflag-banner|btn--emergency|badge--redflag|[\"']redflag[\"']")


def _redflag_hexes() -> set[str]:
    """Every raw colour value assigned to a red-flag token, light and dark."""
    hexes = re.findall(r"--color-(?:on-)?redflag[\w-]*:\s*(#[0-9A-Fa-f]{6})", TOKENS.read_text())
    assert len(hexes) >= 8, "red-flag tokens not found in tokens.css"
    return {h.lower() for h in hexes}


def redflag_colour_violations(files: dict[Path, str], hexes: set[str]) -> list[str]:
    """Uses of the reserved colour outside the alert components ([] = pass)."""
    bad: list[str] = []
    for path, text in files.items():
        low = text.lower()
        if path not in (TOKENS, REDFLAG_CSS):
            if REDFLAG_TOKEN.search(text):
                bad.append(f"{path.name}: red-flag token")
            bad += [f"{path.name}: raw red-flag colour {h}" for h in hexes if h in low]
        if path != REDFLAG_CSS and path not in REDFLAG_CLASS_USERS and REDFLAG_CLASS.search(text):
            bad.append(f"{path.name}: red-flag class")
    return bad


def _web_sources() -> dict[Path, str]:
    exts = {".css", ".ts", ".tsx", ".html", ".json"}
    files = {p: p.read_text(encoding="utf-8") for p in WEB_SRC.rglob("*") if p.suffix in exts}
    index = WEB_SRC.parent / "index.html"
    files[index] = index.read_text(encoding="utf-8")
    return files


def test_h17_c1_reserved_colour_icon_text() -> None:
    """H17-C1: Reserved red-flag colour, always with icon + text; never colour alone."""
    hexes = _redflag_hexes()
    files = _web_sources()
    assert len(files) > 20
    assert redflag_colour_violations(files, hexes) == []

    # Positive controls: the check must catch each kind of misuse.
    fake = WEB_SRC / "components" / "Button.tsx"
    assert redflag_colour_violations({fake: ".x{color:var(--color-redflag)}"}, hexes)
    assert redflag_colour_violations({fake: "const c = '#B3261E';"}, hexes)
    assert redflag_colour_violations({fake: '<b className="btn--emergency"/>'}, hexes)
    assert redflag_colour_violations({WEB_SRC / "x.css": ".danger{background:#ff6f61}"}, hexes)

    # Icon + text, never colour alone: the banner is role="alert" with an icon and text; every
    # status badge kind declares an icon and a translated label (rendering is checked in
    # apps/web/tests/components.test.tsx).
    banner = (WEB_SRC / "components" / "alerts" / "RedFlagBanner.tsx").read_text()
    assert 'role="alert"' in banner and "⚠" in banner and 't("redflag.label")' in banner
    badges = (WEB_SRC / "components" / "StatusBadge.tsx").read_text()
    entries = re.findall(r'^\s+(\w+): \{ icon: "([^"]+)", label: "(badge\.\w+)"', badges, re.M)
    assert len(entries) == 10 and dict((k, i) for k, i, _ in entries)["redFlag"] == "⚠"


def test_h17_c2_alert_needs_action(api, su, factory) -> None:
    """H17-C2: Red-flag alerts cannot be dismissed without an action (take over, assign, call);
    audited.

    Server side (ADR 0023 §4): an escalation in `GET /frontdesk/queue` stays unacknowledged
    until one of the three actions is recorded; there is no other way to acknowledge it; any
    other action is refused; each action is an append-only row plus an audit entry; and an
    action never changes or closes the escalation (rule 2). Client side: the banner has no
    dismiss/close control (checked in the web source)."""
    import psycopg

    pid = factory.patient()
    esc = su.execute(
        "INSERT INTO escalations (patient_id, channel, source, severity, reason_codes, "
        "raised_by_service) VALUES (%s, 'chat', 'rules', 'emergency', '{t.h17c2}', 'tests') "
        "RETURNING id",
        (pid,),
    ).fetchone()[0]
    fd = factory.user("front_desk")
    hs = {"Authorization": f"Bearer {fd.token}"}

    def item() -> dict:
        q = api.get("/frontdesk/queue", headers=hs).json()
        return next(i for i in q if i.get("id") == str(esc))

    def esc_row() -> tuple:
        return su.execute("SELECT * FROM escalation_status WHERE id = %s", (esc,)).fetchone()

    before = esc_row()
    assert item()["acknowledged"] is False and item()["actions"] == []
    for bad in ("dismiss", "close", "acknowledge", ""):
        r = api.post(f"/frontdesk/escalations/{esc}/actions", json={"action": bad}, headers=hs)
        assert r.status_code == 422, bad
    assert item()["acknowledged"] is False
    r = api.post(f"/frontdesk/escalations/{esc}/actions", json={"action": "call_patient"},
                 headers=hs)  # fmt: skip
    assert r.status_code == 200, r.text
    assert item()["acknowledged"] is True and item()["actions"] == ["call_patient"]
    # the escalation itself is unchanged (still open, same severity): only a clinician resolves
    assert esc_row() == before
    # audited, with the acting user
    assert su.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'escalation.alert_action' "
        "AND entity_id = %s AND actor_id = %s",
        (str(esc), str(fd.id)),
    ).fetchone() == (1,)
    # append-only
    for sql in ("UPDATE alert_actions SET action = 'take_over'", "DELETE FROM alert_actions"):
        with pytest.raises(psycopg.Error), su.transaction():
            su.execute(sql + " WHERE escalation_id = %s", (esc,))
    # the banner offers no way to dismiss it without an action
    banner = (WEB_SRC / "components" / "alerts" / "RedFlagBanner.tsx").read_text()
    code = re.sub(r"//[^\n]*|/\*.*?\*/", "", banner, flags=re.S)
    assert not re.search(r"dismiss|onClose|close|Escape|keydown|setTimeout", code, re.I)
    assert len(re.findall(r"<button\b", code)) == 3  # exactly the three actions


def test_h17_c3_escalations_pinned_top(api, su, factory) -> None:
    """H17-C3: Front-desk queue sorted by urgency; escalations pinned at the top.

    `GET /frontdesk/queue` (ADR 0021): open escalations first (emergency, urgent, review), then
    the other queue items by urgency, oldest first within a level. Escalations raised AFTER an
    urgent alert still come first."""
    pid = factory.patient()
    su.execute(
        "INSERT INTO staff_alerts (kind, audience, severity, reason_codes) "
        "VALUES ('outbound_blocked', 'front_desk', 'urgent', '{t.h17c3}')"
    )
    for sev in ("review", "emergency", "urgent"):
        su.execute(
            "INSERT INTO escalations (patient_id, channel, source, severity, reason_codes, "
            "raised_by_service) VALUES (%s, 'chat', 'rules', %s, '{t.h17c3}', 'tests')",
            (pid, sev),
        )
    fd = factory.user("front_desk")
    q = api.get("/frontdesk/queue", headers={"Authorization": f"Bearer {fd.token}"}).json()
    kinds = [i["kind"] for i in q]
    n_esc = kinds.count("escalation")
    assert n_esc >= 3 and kinds[:n_esc] == ["escalation"] * n_esc
    rank = {"emergency": 0, "urgent": 1, "review": 2, "info": 3}
    esc = [rank[i["urgency"]] for i in q[:n_esc]]
    rest = [rank[i["urgency"]] for i in q[n_esc:]]
    assert esc == sorted(esc) and rest == sorted(rest)


@pytest.mark.skip(reason="implemented in Phase 13")
def test_h17_c4_unacknowledged_renotify() -> None:
    """H17-C4: An unacknowledged alert re-notifies and escalates after a timeout."""
