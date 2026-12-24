"""After-visit summary API: clinician review queue and patient delivery (ADR 0034).

Clinician (role clinician only, every route):
- `GET  /reviews/visit-summaries/candidates`  closed encounters with an approved note and no live
  summary (newest 20);
- `POST /reviews/visit-summaries` {encounter_id}  the 30B drafts the next steps, the server
  composes EN + UR from database facts, and BOTH texts are checked (deterministic + guard B);
- `GET  /reviews/queue`  summaries with at least one language still draft;
- `PUT  /reviews/visit-summaries/texts/{id}` {body}  a clinician edits a draft; re-checked;
- `POST /reviews/visit-summaries/texts/{id}/approve`  checks the exact body again; only a pass
  approves (also enforced by a CHECK in Postgres), then delivers that language to the patient's
  web page and, on the first approved language, sends the approved `avs.ready_sms` (no clinical
  content);
- `POST /reviews/visit-summaries/texts/{id}/reject` {reason}.

Patient (verified web session): `GET /patient/visit-summaries` returns ONLY the session
patient's languages that were approved and passed the gate, re-checked in the query (point of
effect); each showing is audited.

No text is logged (H11-C6); audit rows carry ids, codes, hashes, the model id and prompt version.
"""

from __future__ import annotations

import difflib
import hashlib
import threading
import uuid
from collections.abc import Callable
from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Request
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from services.api.auth import CurrentUser, require_roles
from services.api.log import log_event
from services.frontdesk.api import Conn, Verified
from services.safety.gate import SessionContext
from services.safety.pg import PgTemplateStore
from services.safety.ports import AuditEntry
from services.safety.templates.registry import TemplateError
from services.staff_messages.api import StaffGuard
from services.visit_summary.checks import AvsCheck, check_avs_text
from services.visit_summary.compose import SAFETY_NET_KEY, compose
from services.visit_summary.draft import PROMPT_VERSION, DraftError, draft_steps
from services.visit_summary.facts import FactsError, load_facts

READY_SMS = "avs.ready_sms"
LANGS = ("en", "ur")

router = APIRouter(prefix="/reviews", tags=["reviews"])
patient = APIRouter(prefix="/patient", tags=["patient"])
Clinician = Annotated[CurrentUser, Depends(require_roles("clinician"))]


# -- the drafting model (shared 30B), built lazily; unit tests install a fake ----------------
class DrafterProvider:
    """Returns `(client, model_id)` or None while the chat endpoint is unavailable."""

    def __init__(self, build: Callable[[], tuple[object, str, Callable[[], bool]]] | None = None):
        self._build = build or _default_build
        self._built: tuple[object, str, Callable[[], bool]] | None = None
        self._lock = threading.Lock()

    def get(self) -> tuple[object, str] | None:
        try:
            with self._lock:
                if self._built is None:
                    self._built = self._build()
            client, model_id, up = self._built
            return (client, model_id) if up() else None
        except Exception:  # noqa: BLE001 - no drafter: drafting unavailable
            return None


def _default_build() -> tuple[object, str, Callable[[], bool]]:
    from services.models.shared import CHAT, SharedModelClient, process_monitor
    from services.staff_messages.guard import _BoundedRecorder

    monitor = process_monitor()
    monitor.start()  # idempotent
    client = SharedModelClient(
        CHAT, monitor, _BoundedRecorder(), timeout_s=30.0, retries=0, deadline_s=35.0
    )
    return client, f"{CHAT.repo_id}@{CHAT.revision}", lambda: monitor.available("chat")


def get_drafter(request: Request) -> tuple[object, str] | None:
    p = getattr(request.app.state, "avs_drafter_provider", None)
    if p is None:
        return None
    try:
        return p.get() if isinstance(p, DrafterProvider) else p()
    except Exception:  # noqa: BLE001
        return None


Drafter = Annotated[tuple[object, str] | None, Depends(get_drafter)]


# -- helpers ----------------------------------------------------------------------------------
def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def safety_net_texts(conn: psycopg.Connection) -> dict[str, str | None]:
    """The approved, effective `avs.safety_net` display text per language (None = not approved)."""
    try:
        tv, _ = PgTemplateStore(conn).current(SAFETY_NET_KEY)
    except (TemplateError, LookupError, KeyError):
        return {lang: None for lang in LANGS}
    return {lang: (tv.forms[lang].display if lang in tv.forms else None) for lang in LANGS}


def _audit(conn: psycopg.Connection, entry: AuditEntry) -> None:
    from services.safety.pg import PgAuditSink  # noqa: PLC0415

    PgAuditSink(conn).write(entry)


def _audit_ai(
    conn,
    action: str,
    entity: str,
    eid: str,
    pid,
    model_id: str,
    pv: str,  # noqa: ANN001
    links: list[str],
    details: dict[str, Any],
) -> None:
    conn.execute(
        "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
        "patient_id, model_id, prompt_version, source_links, details) "
        "VALUES ('ai', 'visit_summary', %s, %s, %s, %s, %s, %s, %s, %s)",
        (action, entity, eid, pid, model_id, pv, Jsonb(links), Jsonb(details)),
    )


def run_check(conn: psycopg.Connection, text_id: uuid.UUID, guard: object | None) -> AvsCheck:
    """Check the CURRENT body of a draft text and record the result (and guard B's verdict as an
    AI output, rule 4)."""
    row = conn.execute(
        "SELECT body, language, patient_id FROM clinic.visit_summary_texts WHERE id = %s",
        (text_id,),
    ).fetchone()
    body, lang, pid = row
    chk = check_avs_text(body, guard, safety_net_texts(conn)[lang])
    with conn.transaction():
        conn.execute(
            "SELECT clinic.record_visit_summary_check(%s, %s, %s, %s, %s)",
            (text_id, chk.result, chk.reason_code[:60], list(chk.codes), _sha(body)),
        )
        if chk.verdict is not None:
            v = chk.verdict
            _audit_ai(
                conn,
                "visit_summary.guard_b",
                "visit_summary_text",
                str(text_id),
                pid,
                v.model_id,
                v.prompt_version,
                [f"visit_summary_text:{text_id}"],
                {"label": v.label, "reason": v.reason, "call_id": v.call_id, "language": lang},
            )
    return chk


def _block_kind(result: str | None, reason: str | None) -> str | None:
    if result != "block" or not reason:
        return None
    return AvsCheck("block", reason).block_kind


def previous_rejected(
    conn: psycopg.Connection,
    encounter_id: uuid.UUID,
    lang: str,
    summary_id: uuid.UUID,
    body: str,
) -> dict[str, Any] | None:
    """The latest REJECTED text of the same visit and language from an earlier draft run, and how
    the new text differs from it (D-2, ADR 0039 §2). `identical` is the "same text as the one you
    rejected" warning; approving such a text needs an explicit confirmation."""
    row = conn.execute(
        "SELECT t.id, t.body, t.rejection_reason, t.rejected_at FROM clinic.visit_summary_texts t "
        "JOIN clinic.visit_summaries s ON s.id = t.summary_id WHERE s.encounter_id = %s "
        "AND t.language = %s AND t.state = 'rejected' AND t.summary_id <> %s "
        "AND s.created_at <= (SELECT created_at FROM clinic.visit_summaries WHERE id = %s) "
        "ORDER BY t.rejected_at DESC NULLS LAST, t.created_at DESC LIMIT 1",
        (encounter_id, lang, summary_id, summary_id),
    ).fetchone()
    if row is None:
        return None
    pid, pbody, reason, at = row
    diff = [
        {"op": "-" if ln[0] == "-" else "+", "line": ln[2:]}
        for ln in difflib.ndiff(pbody.splitlines(), body.splitlines())
        if ln[:1] in ("-", "+")
    ]
    return {
        "id": pid,
        "body": pbody,
        "rejection_reason": reason,
        "rejected_at": at,
        "identical": pbody.strip() == body.strip(),
        "changes": diff,
    }


def live_languages(conn: psycopg.Connection, encounter_id: uuid.UUID) -> set[str]:
    rows = conn.execute(
        "SELECT DISTINCT t.language FROM clinic.visit_summaries s JOIN clinic.visit_summary_texts "
        "t ON t.summary_id = s.id WHERE s.encounter_id = %s AND t.state IN ('draft', 'approved')",
        (encounter_id,),
    ).fetchall()
    return {r[0] for r in rows}


def load_item(conn: psycopg.Connection, summary_id: uuid.UUID) -> dict[str, Any]:
    s = conn.execute(
        "SELECT s.id, s.encounter_id, s.patient_id, pa.given_name || ' ' || pa.family_name, "
        "pa.mrn, pa.preferred_language, s.facts, s.created_at, s.model_id, s.prompt_version, "
        "s.dropped_steps, s.note_version_id, nv.body FROM clinic.visit_summaries s "
        "JOIN clinic.patients pa ON pa.id = s.patient_id "
        "JOIN clinic.note_versions nv ON nv.id = s.note_version_id WHERE s.id = %s",
        (summary_id,),
    ).fetchone()
    if s is None:
        raise HTTPException(404, "not_found")
    texts = conn.execute(
        "SELECT t.id, t.language, t.body, t.draft_body, t.edited_by IS NOT NULL, t.state, "
        "t.check_result, t.check_reason_code, t.check_codes, u.display_name, t.approved_at, "
        "t.rejection_reason FROM clinic.visit_summary_texts t "
        "LEFT JOIN clinic.users u ON u.id = t.approved_by WHERE t.summary_id = %s "
        "ORDER BY t.language = 'ur', t.language",
        (summary_id,),
    ).fetchall()
    facts = s[6]
    prev = {t[1]: previous_rejected(conn, s[1], t[1], s[0], t[2]) for t in texts}
    return {
        "kind": "after_visit_summary",
        "summary_id": s[0],
        "encounter_id": s[1],
        "patient_id": s[2],
        "patient_name": s[3],
        "mrn": s[4],
        "preferred_language": s[5],
        "visit_date": facts.get("visit_date"),
        "clinician_name": facts.get("clinician_name"),
        "created_at": s[7],
        "model_id": s[8],
        "prompt_version": s[9],
        "dropped_steps": s[10],
        "source_note": {"note_version_id": s[11], "body": s[12]},
        "facts": {
            k: facts.get(k)
            for k in ("tests", "test_labels", "referrals", "follow_ups", "next_appointment")
        },
        "texts": [
            {
                "id": t[0],
                "language": t[1],
                "body": t[2],
                "draft_body": t[3],
                "edited": t[4],
                "state": t[5],
                "check": {
                    "result": t[6],
                    "reason_code": t[7],
                    "codes": list(t[8] or []),
                    "block_kind": _block_kind(t[6], t[7]),
                },
                "approved_by_name": t[9],
                "approved_at": t[10],
                "rejection_reason": t[11],
                "previous_rejected": prev.get(t[1]),
            }
            for t in texts
        ],
    }


def _text(conn: psycopg.Connection, text_id: uuid.UUID) -> tuple:
    row = conn.execute(
        "SELECT t.id, t.summary_id, t.patient_id, t.language, t.body, t.state, t.model_id, "
        "t.prompt_version, t.source_links FROM clinic.visit_summary_texts t WHERE t.id = %s",
        (text_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(404, "not_found")
    return row


# -- clinician routes -------------------------------------------------------------------------
@router.get("/visit-summaries/candidates")
def candidates(conn: Conn, _: Clinician) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT e.id, e.patient_id, pa.given_name || ' ' || pa.family_name, pa.mrn, "
        "(e.started_at AT TIME ZONE 'Asia/Karachi')::date, pr.display_name, nv.id "
        "FROM clinic.encounters e JOIN clinic.patients pa ON pa.id = e.patient_id "
        "JOIN clinic.providers pr ON pr.id = e.provider_id "
        "JOIN clinic.notes n ON n.encounter_id = e.id "
        "JOIN clinic.note_versions nv ON nv.note_id = n.id AND nv.state = 'approved' "
        "WHERE e.status = 'closed' AND (SELECT count(DISTINCT t.language) FROM "
        "clinic.visit_summaries s JOIN clinic.visit_summary_texts t ON t.summary_id = s.id "
        "WHERE s.encounter_id = e.id AND t.state IN ('draft', 'approved')) < 2 "
        "ORDER BY e.ended_at DESC NULLS LAST LIMIT 20"
    ).fetchall()
    out = []
    for r in rows:
        live = live_languages(conn, r[0])
        rej = conn.execute(
            "SELECT t.language, t.rejection_reason FROM clinic.visit_summary_texts t "
            "JOIN clinic.visit_summaries s ON s.id = t.summary_id WHERE s.encounter_id = %s "
            "AND t.state = 'rejected' ORDER BY t.rejected_at DESC NULLS LAST",
            (r[0],),
        ).fetchall()
        reasons: dict[str, str] = {}
        for lang, reason in rej:
            reasons.setdefault(lang, reason)
        out.append(
            {
                "encounter_id": r[0],
                "patient_id": r[1],
                "patient_name": r[2],
                "mrn": r[3],
                "visit_date": r[4].isoformat(),
                "clinician_name": r[5],
                "note_version_id": r[6],
                # D-2: a visit whose summary was rejected is offered again as "Draft again"
                "redraft": bool(rej),
                "missing_languages": [lang for lang in LANGS if lang not in live],
                "rejection_reasons": reasons,
            }
        )
    return out


class DraftIn(BaseModel):
    encounter_id: uuid.UUID


@router.post("/visit-summaries", status_code=201)
def create_draft(
    body: DraftIn, conn: Conn, user: Clinician, guard: StaffGuard, drafter: Drafter
) -> dict[str, Any]:
    try:
        f = load_facts(conn, body.encounter_id)
    except FactsError as exc:
        raise HTTPException(404 if exc.code == "not_found" else 409, exc.code) from exc
    # D-2: draft only the languages with no draft or approved text; after a rejection this is
    # "Draft again" for the rejected language(s). Both live: nothing to draft.
    live = live_languages(conn, f.encounter_id)
    langs = [lang for lang in LANGS if lang not in live]
    if not langs:
        raise HTTPException(409, "summary_exists")
    redraft_of = [
        str(r[0])
        for r in conn.execute(
            "SELECT DISTINCT s.id FROM clinic.visit_summaries s JOIN clinic.visit_summary_texts t "
            "ON t.summary_id = s.id WHERE s.encounter_id = %s AND t.state = 'rejected'",
            (f.encounter_id,),
        ).fetchall()
    ]
    client, model_id = drafter if drafter else (None, "unavailable")
    try:
        d = draft_steps(client, f, model_id)
    except DraftError as exc:
        _audit(
            conn,
            AuditEntry(
                "user",
                str(user.id),
                "visit_summary.draft_failed",
                "encounter",
                str(f.encounter_id),
                f.patient_id,
                {"code": exc.code, "call_id": exc.call_id, "prompt_version": PROMPT_VERSION},
            ),
        )
        log_event("visit_summary.draft_failed", code=exc.code)
        raise HTTPException(503 if exc.code == "drafting_unavailable" else 502, exc.code) from exc
    nets = safety_net_texts(conn)
    links = [*f.source_links(), *dict.fromkeys(s.link for s in d.steps)]
    with conn.transaction():
        sid = conn.execute(
            "INSERT INTO clinic.visit_summaries (patient_id, encounter_id, note_version_id, facts, "
            "dropped_steps, model_id, prompt_version, source_links, requested_by) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id",
            (
                f.patient_id,
                f.encounter_id,
                f.note_version_id,
                Jsonb(f.as_json()),
                d.dropped,
                model_id,
                PROMPT_VERSION,
                Jsonb(links),
                user.id,
            ),
        ).fetchone()[0]
        text_ids = []
        for lang in langs:
            # A missing safety-net approval still drafts (with the catalog wording) but blocks.
            text = compose(f, d.steps, {k: v or _catalog_net(k) for k, v in nets.items()}, lang)
            text_ids.append(
                conn.execute(
                    "INSERT INTO clinic.visit_summary_texts (summary_id, patient_id, language, "
                    "body, "
                    "draft_body, origin, model_id, prompt_version, source_links) "
                    "VALUES (%s, %s, %s, %s, %s, 'ai', %s, %s, %s) RETURNING id",
                    (sid, f.patient_id, lang, text, text, model_id, PROMPT_VERSION, Jsonb(links)),
                ).fetchone()[0]
            )
        _audit_ai(
            conn,
            "visit_summary.drafted",
            "visit_summary",
            str(sid),
            f.patient_id,
            model_id,
            PROMPT_VERSION,
            links,
            {
                "call_id": d.call_id,
                "steps": len(d.steps),
                "dropped_steps": d.dropped,
                "drop_reasons": d.drop_reasons,
                "requested_by": str(user.id),
                "languages": langs,
                "redraft_of": redraft_of,
            },
        )
    for tid in text_ids:
        run_check(conn, tid, guard)
    item = load_item(conn, sid)
    same = [t["language"] for t in item["texts"] if (t["previous_rejected"] or {}).get("identical")]
    if same:
        # Never silently offer an already-rejected identical text again (D-2).
        _audit(
            conn,
            AuditEntry(
                "user",
                str(user.id),
                "visit_summary.redraft_identical",
                "visit_summary",
                str(sid),
                f.patient_id,
                {"languages": same, "redraft_of": redraft_of},
            ),
        )
    log_event("visit_summary.drafted", summary_id=sid, dropped=d.dropped, identical=len(same))
    return item


def _catalog_net(lang: str) -> str:
    from services.safety.templates.registry import load_catalog  # noqa: PLC0415

    return load_catalog()[SAFETY_NET_KEY].forms[lang].display


@router.get("/queue")
def queue(conn: Conn, _: Clinician) -> dict[str, Any]:
    ids = conn.execute(
        "SELECT s.id FROM clinic.visit_summaries s WHERE EXISTS (SELECT 1 FROM "
        "clinic.visit_summary_texts t WHERE t.summary_id = s.id AND t.state = 'draft') "
        "ORDER BY s.created_at LIMIT 50"
    ).fetchall()
    return {"items": [load_item(conn, r[0]) for r in ids]}


class EditIn(BaseModel):
    body: str = Field(min_length=1, max_length=4000)


def _db_error(exc: psycopg.Error) -> HTTPException:
    if isinstance(exc, psycopg.errors.InsufficientPrivilege):
        return HTTPException(403, "forbidden")
    if isinstance(exc, psycopg.errors.CheckViolation):
        return HTTPException(409, "not_draft")
    return HTTPException(409, "conflict")


@router.put("/visit-summaries/texts/{text_id}")
def edit_text(
    text_id: uuid.UUID, body: EditIn, conn: Conn, user: Clinician, guard: StaffGuard
) -> dict[str, Any]:
    t = _text(conn, text_id)
    if t[5] != "draft":
        raise HTTPException(409, "not_draft")
    new = body.body.strip()
    if not new:
        raise HTTPException(422, "empty")
    try:
        conn.execute(
            "SELECT clinic.edit_visit_summary_text(%s, %s, %s)", (text_id, user.token, new)
        )
    except psycopg.Error as exc:
        raise _db_error(exc) from exc
    run_check(conn, text_id, guard)
    return load_item(conn, t[1])


def _notify_ready(conn: psycopg.Connection, patient_id: uuid.UUID) -> dict[str, Any]:
    from services.frontdesk.outbound import PgOutbound  # noqa: PLC0415
    from services.safety.provenance import config_slot  # noqa: PLC0415

    row = conn.execute(
        "SELECT phone, preferred_language FROM clinic.patients WHERE id = %s", (patient_id,)
    ).fetchone()
    if not row or not row[0]:
        return {"sent": False, "reason_code": "sms.no_registered_phone"}
    out = PgOutbound(conn)
    try:
        d = out.send_template(
            channel="sms",
            language=row[1] if row[1] in LANGS else "en",
            template_key=READY_SMS,
            slots={"clinic_name": config_slot(out.config, "clinic_name")},
            recipient=row[0],  # the registered number (system data)
            session=SessionContext(f"visit_summary:sms:{patient_id}"),
            patient_id=patient_id,
        )
    except Exception:  # noqa: BLE001 - the summary is delivered on the web either way
        return {"sent": False, "reason_code": "sms.error"}
    return {"sent": bool(d.allowed), "reason_code": None if d.allowed else d.reason_code}


class ApproveIn(BaseModel):
    # D-2: required to approve a text identical to one this visit already had rejected.
    confirm_identical_to_rejected: bool = False


@router.post("/visit-summaries/texts/{text_id}/approve")
def approve_text(
    text_id: uuid.UUID,
    conn: Conn,
    user: Clinician,
    guard: StaffGuard,
    body: ApproveIn | None = None,
) -> dict[str, Any]:
    t = _text(conn, text_id)
    tid, sid, pid, lang, text, state, model_id, pv, links = t
    if state != "draft":
        raise HTTPException(409, "not_draft")
    enc = conn.execute(
        "SELECT encounter_id FROM clinic.visit_summaries WHERE id = %s", (sid,)
    ).fetchone()[0]
    prev = previous_rejected(conn, enc, lang, sid, text)
    if prev and prev["identical"] and not (body and body.confirm_identical_to_rejected):
        raise HTTPException(
            409,
            {
                "code": "identical_to_rejected",
                "rejected_text_id": str(prev["id"]),
                "rejection_reason": prev["rejection_reason"],
            },
        )
    chk = run_check(conn, tid, guard)  # the exact body that will be sent
    if chk.result != "pass":
        raise HTTPException(
            409,
            {"code": "check_blocked", "reason_code": chk.reason_code, "block_kind": chk.block_kind},
        )
    try:
        with conn.transaction():
            conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"avs:{sid}",))
            first = conn.execute(
                "SELECT count(*) = 0 FROM clinic.visit_summary_texts WHERE summary_id = %s "
                "AND state = 'approved'",
                (sid,),
            ).fetchone()[0]
            conn.execute(
                "SELECT clinic.clinic_transition('visit_summary_text', %s, 'approved', %s)",
                (tid, user.token),
            )
            mid = conn.execute(
                "INSERT INTO clinic.patient_messages (patient_id, channel, kind, body_text, "
                "origin, "
                "model_id, prompt_version, source_links, visit_summary_text_id) "
                "VALUES (%s, 'web', 'after_visit_summary', %s, 'ai', %s, %s, %s, %s) RETURNING id",
                (pid, text, model_id, pv, Jsonb([f"visit_summary_text:{tid}", *links]), tid),
            ).fetchone()[0]
            conn.execute(
                "SELECT clinic.clinic_transition('patient_message', %s, 'approved', %s)",
                (mid, user.token),
            )
            conn.execute("SELECT clinic.queue_patient_message(%s)", (mid,))
            # The gate decision on this exact body is the check above (sha256 recorded in the
            # DB CHECK of the approved text): deterministic checks + guard B passed.
            result = conn.execute(
                "SELECT clinic.record_gate_result(%s, 'pass', 'avs.checked')", (mid,)
            ).fetchone()[0]
            _audit(
                conn,
                AuditEntry(
                    "user",
                    str(user.id),
                    "visit_summary.delivered",
                    "visit_summary_text",
                    str(tid),
                    pid,
                    {
                        "language": lang,
                        "patient_message_id": str(mid),
                        "gate": result,
                        "channel": "web",
                        "confirmed_identical_to_rejected": bool(prev and prev["identical"]),
                    },
                ),
            )
    except psycopg.Error as exc:
        raise _db_error(exc) from exc
    sms = _notify_ready(conn, pid) if first else {"sent": False, "reason_code": "sms.already_sent"}
    log_event("visit_summary.approved", text_id=tid, language=lang, sms=sms["sent"])
    return {"item": load_item(conn, sid), "delivered": result == "pass", "sms": sms}


class RejectIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/visit-summaries/texts/{text_id}/reject")
def reject_text(text_id: uuid.UUID, body: RejectIn, conn: Conn, user: Clinician) -> dict[str, Any]:
    t = _text(conn, text_id)
    if t[5] != "draft":
        raise HTTPException(409, "not_draft")
    reason = body.reason.strip()
    if len(reason) < 3:
        raise HTTPException(422, "reason_required")
    try:
        conn.execute(
            "SELECT clinic.clinic_transition('visit_summary_text', %s, 'rejected', %s, %s)",
            (text_id, user.token, reason),
        )
    except psycopg.Error as exc:
        raise _db_error(exc) from exc
    return load_item(conn, t[1])


# -- patient ------------------------------------------------------------------------------------
@patient.get("/visit-summaries")
def my_visit_summaries(conn: Conn, ps: Verified) -> dict[str, Any]:
    """Only this session's patient; only approved languages delivered through the gate."""
    lang = conn.execute(
        "SELECT preferred_language FROM clinic.patients WHERE id = %s", (ps.patient_id,)
    ).fetchone()
    rows = conn.execute(
        "SELECT s.id, s.facts ->> 'visit_date', s.facts ->> 'clinician_name', t.language, t.body, "
        "pm.sent_at, pm.id FROM clinic.patient_messages pm "
        "JOIN clinic.visit_summary_texts t ON t.id = pm.visit_summary_text_id "
        "JOIN clinic.visit_summaries s ON s.id = t.summary_id "
        "WHERE pm.patient_id = %s AND t.patient_id = pm.patient_id "
        "AND pm.kind = 'after_visit_summary' AND pm.state = 'sent' AND pm.gate_result = 'pass' "
        "AND t.state = 'approved' AND pm.body_text = t.body "
        "ORDER BY s.created_at DESC, pm.sent_at LIMIT 40",
        (ps.patient_id,),
    ).fetchall()
    out: dict[uuid.UUID, dict[str, Any]] = {}
    for sid, vdate, clin, tl, body, sent, _mid in rows:
        item = out.setdefault(
            sid,
            {
                "id": sid,
                "visit_date": vdate,
                "clinician_name": clin,
                "texts": {},
                "delivered_at": sent,
            },
        )
        item["texts"].setdefault(tl, body)
    if rows:
        _audit(
            conn,
            AuditEntry(
                "service",
                "frontdesk.patient_web",
                "visit_summary.shown",
                "visit_summary",
                None,
                ps.patient_id,
                {
                    "message_ids": [str(r[6]) for r in rows],
                    "channel": "web",
                    "patient_session": True,
                },
            ),
        )
    return {
        "preferred_language": lang[0] if lang and lang[0] in LANGS else "en",
        "summaries": list(out.values()),
    }
