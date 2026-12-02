"""Identity verification before any PHI disclosure, chat and voice (H05-C1, H12-C2; ADR 0013).

Factor 1: MRN, or registered phone, plus date of birth. Factor 2: a one-time code sent to the
patient's REGISTERED phone (from the record, never a number the caller supplies) through the
OutboundSender, i.e. the gate and the mock SMS outbox (ADR 0008).

- The response to `start()` is the same whether or not the details matched (no enumeration).
- 3 failures (wrong details, wrong or expired code) lock the session AND the identifier for
  15 minutes; the patient gets the approved "locked" template and the front desk an alert.
- Every attempt is audited (identity.attempt) with an outcome code; the audit holds no MRN,
  phone, date of birth or code, only the matched patient id when there is one.
- The verifier binds the session to exactly one patient id. The gate checks that PHI templates
  go only to that patient.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from services.safety.config import SafetyConfig
from services.safety.gate import OutboundMessage, OutboundSender, SessionContext
from services.safety.normalise import fold
from services.safety.ports import Alert, AlertSink, AuditEntry, AuditSink
from services.safety.provenance import PatientText, config_slot, new_otp


def _text(v: object) -> str | None:
    """Patient input arrives as PatientText (or plain text in tests); only used for lookups."""
    if isinstance(v, PatientText):
        return v.raw
    return v if isinstance(v, str) else None


MAX_FAILURES = 3
LOCKOUT = dt.timedelta(minutes=15)
OTP_TTL = dt.timedelta(minutes=5)


@dataclass(frozen=True)
class PatientIdentity:
    patient_id: uuid.UUID
    mrn: str
    date_of_birth: dt.date
    phone: str | None
    preferred_language: str = "en"


class PatientDirectory(Protocol):
    def by_mrn(self, mrn: str) -> PatientIdentity | None: ...

    def by_phone(self, phone: str) -> list[PatientIdentity]: ...


class InMemoryDirectory:
    def __init__(self, patients: list[PatientIdentity]) -> None:
        self.patients = patients

    def by_mrn(self, mrn: str) -> PatientIdentity | None:
        return next((p for p in self.patients if p.mrn == mrn), None)

    def by_phone(self, phone: str) -> list[PatientIdentity]:
        return [p for p in self.patients if p.phone == phone]


@dataclass
class _State:
    failures: int = 0
    locked_until: dt.datetime | None = None
    candidate: PatientIdentity | None = None
    otp_sha256: str | None = None
    otp_salt: str = ""
    otp_expires: dt.datetime | None = None
    verified_patient_id: uuid.UUID | None = None
    ident: str | None = None  # identifier key of the pending challenge


@dataclass(frozen=True)
class Step:
    status: str  # challenge_issued | verified | failed | locked | expired | bad_input
    verified_patient_id: uuid.UUID | None = None


def parse_dob(raw: object) -> dt.date | None:
    """Accepts a date, or text YYYY-MM-DD / DD-MM-YYYY / DD/MM/YYYY (Urdu digits folded)."""
    if isinstance(raw, dt.date):
        return raw
    raw = _text(raw)
    if raw is None:
        return None
    s = fold(raw).strip()
    m = re.fullmatch(r"(\d{4})[-/. ](\d{1,2})[-/. ](\d{1,2})", s)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.fullmatch(r"(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{4})", s)
        if not m:
            return None
        d, mo, y = map(int, m.groups())
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def _norm_digits(raw: str) -> str:
    return re.sub(r"[^0-9+]", "", fold(raw))


class IdentityVerifier:
    def __init__(
        self,
        directory: PatientDirectory,
        sender: OutboundSender,
        audit: AuditSink,
        alerts: AlertSink,
        config: SafetyConfig,
        *,
        clock: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    ) -> None:
        self.directory = directory
        self.sender = sender
        self.audit = audit
        self.alerts = alerts
        self.config = config
        self.clock = clock
        self._sessions: dict[str, _State] = {}
        self._identifiers: dict[str, _State] = {}  # lockout per identifier, across sessions

    # -- helpers -------------------------------------------------------------------------------
    @staticmethod
    def _ident_key(kind: str, value: str) -> str:
        return hashlib.sha256(f"{kind}:{value}".encode()).hexdigest()

    def _audit(
        self,
        session: SessionContext,
        outcome: str,
        method: str,
        st: _State,
        patient_id: uuid.UUID | None = None,
    ) -> None:
        # Raises on failure: an unaudited attempt must not proceed (rule 4).
        self.audit.write(
            AuditEntry(
                actor_type="service",
                actor_id="safety.identity",
                action="identity.attempt",
                entity_type="session",
                entity_id=hashlib.sha256(session.session_ref.encode()).hexdigest()[:32],
                patient_id=patient_id,
                details={"method": method, "outcome": outcome, "failures": st.failures},
            )
        )

    def _locked(self, *states: _State) -> bool:
        now = self.clock()
        return any(s.locked_until is not None and s.locked_until > now for s in states)

    def _fail(
        self,
        session: SessionContext,
        channel: str,
        language: str,
        method: str,
        states: list[_State],
        outcome: str,
    ) -> Step:
        for s in states:
            s.failures += 1
            s.candidate = None
            s.otp_sha256 = None
        if any(s.failures >= MAX_FAILURES for s in states):
            until = self.clock() + LOCKOUT
            for s in states:
                s.locked_until = until
                s.failures = 0
            self._audit(session, "locked", method, states[0])
            self._lock_actions(session, channel, language)
            return Step("locked")
        self._audit(session, outcome, method, states[0])
        return Step("failed")

    def _lock_actions(self, session: SessionContext, channel: str, language: str) -> None:
        self.alerts.alert(
            Alert(
                "identity_locked",
                "front_desk",
                "urgent",
                session.session_ref,
                None,
                ("identity.locked",),
            )
        )
        if channel != "sms":
            self.sender.send(
                OutboundMessage(
                    channel=channel,
                    language=language,
                    template_key="identity.locked",
                    slots={"clinic_phone": config_slot(self.config, "clinic_phone")},
                    session=session,
                    recipient=session.session_ref,
                )
            )

    # -- API -----------------------------------------------------------------------------------
    def start(
        self,
        session: SessionContext,
        *,
        dob: object,
        mrn: object = None,
        phone: object = None,
        channel: str = "chat",
        language: str = "en",
    ) -> Step:
        st = self._sessions.setdefault(session.session_ref, _State())
        mrn, phone = _text(mrn), _text(phone)
        method = "mrn" if mrn else "phone" if phone else "none"
        if not (mrn or phone):
            self._audit(session, "bad_input", method, st)
            return Step("bad_input")
        ident = self._ident_key(method, mrn.strip().upper() if mrn else _norm_digits(phone or ""))
        ist = self._identifiers.setdefault(ident, _State())
        if self._locked(st, ist):
            self._audit(session, "locked", method, st)
            return Step("locked")
        when = parse_dob(dob)
        match: PatientIdentity | None = None
        if when is not None:
            if mrn:
                p = self.directory.by_mrn(mrn.strip().upper())
                match = p if p and p.date_of_birth == when else None
            else:
                ps = [
                    p
                    for p in self.directory.by_phone(_norm_digits(phone or ""))
                    if p.date_of_birth == when
                ]
                match = ps[0] if len(ps) == 1 else None  # ambiguous = no match (human path)
        if match is None or not match.phone:
            self._fail(session, channel, language, method, [st, ist], "no_match")
            # Same answer as a match (no enumeration), unless now locked.
            return Step("locked") if self._locked(st, ist) else Step("challenge_issued")
        otp_slot, code = new_otp()
        st.candidate = match
        st.ident = ident
        st.otp_salt = secrets.token_hex(16)
        st.otp_sha256 = hashlib.sha256((st.otp_salt + code).encode()).hexdigest()
        st.otp_expires = self.clock() + OTP_TTL
        st.verified_patient_id = None
        decision = self.sender.send(
            OutboundMessage(
                channel="sms",
                language="ur" if match.preferred_language == "ur" else "en",
                template_key="identity.otp_code",
                slots={
                    "otp_code": otp_slot,
                    "clinic_name": config_slot(self.config, "clinic_name"),
                },
                session=session,
                recipient=match.phone,  # registered number from the record (system data)
            )
        )
        self._audit(
            session, "otp_sent" if decision.allowed else "otp_blocked", method, st, match.patient_id
        )
        return Step("challenge_issued")

    def confirm(
        self, session: SessionContext, code: object, *, channel: str = "chat", language: str = "en"
    ) -> Step:
        st = self._sessions.setdefault(session.session_ref, _State())
        code = _text(code) or ""
        cand = st.candidate
        ist = self._identifiers.get(st.ident or "") or _State()
        if self._locked(st, ist):
            self._audit(session, "locked", "otp", st)
            return Step("locked")
        if cand is None or st.otp_sha256 is None or st.otp_expires is None:
            return self._fail(session, channel, language, "otp", [st], "no_challenge")
        if self.clock() > st.otp_expires:
            return self._fail(session, channel, language, "otp", [st, ist], "expired")
        given = hashlib.sha256((st.otp_salt + _norm_digits(str(code))).encode()).hexdigest()
        if not hmac.compare_digest(given, st.otp_sha256):
            return self._fail(session, channel, language, "otp", [st, ist], "wrong_code")
        st.verified_patient_id = cand.patient_id
        st.failures = 0
        st.otp_sha256 = None
        self._audit(session, "verified", "otp", st, cand.patient_id)
        return Step("verified", cand.patient_id)

    def verified_patient(self, session_ref: str) -> uuid.UUID | None:
        st = self._sessions.get(session_ref)
        return st.verified_patient_id if st else None

    def session_context(self, session_ref: str, *, human_takeover: bool = False) -> SessionContext:
        return SessionContext(session_ref, self.verified_patient(session_ref), human_takeover)
