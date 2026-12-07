"""Q&A orchestration: open ONE patient, answer a question as an event stream, show a source.

Scoping (H06): the patient is chosen by `open_patient`, which records (user -> patient) in
Valkey (in-process fallback). `ask` refuses any patient id other than the one this user has
open, then loads records ONLY through `load_effective_records(conn, that id)`. Refs in the
prompt map only to those records; citations are checked against them (services.qa.answer).

Audit (rule 4, append-only `audit_log`): `qa.patient_opened` and `qa.question` (actor user);
`qa.answer` (actor ai: model ids of chat/embed/rerank, prompt version, source links = the
supporting record ids, or the consulted records for "Not in record"); `qa.answer_failed`
(service) on a model fault; `qa.record_viewed` (user). An audit failure fails closed: the
question is not answered / the verified answer is not released.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from services.models.client import ModelUnavailable
from services.qa import NOT_IN_RECORD
from services.qa.answer import (
    MAX_TOKENS,
    PROMPT_VERSION,
    MarkerStripper,
    build_context,
    check_citations,
)
from services.qa.models import QAModels
from services.qa.records import Record, load_effective_records, patient_exists
from services.qa.retrieval import KV, build_index, search
from services.qa.structured import lookups

OPEN_PREFIX = "qa:v1:open:"
OPEN_TTL_S = 4 * 3600
TABLE_LABEL = {
    "encounters": "Visit",
    "note_versions": "Note",
    "results": "Result",
    "vitals": "Vitals",
    "medications": "Medication",
    "orders": "Order",
    "appointments": "Appointment",
    "follow_ups": "Follow-up",
    "referrals": "Referral",
}


class QAError(Exception):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(code)
        self.code, self.message = code, message


def audit(
    conn: psycopg.Connection,
    *,
    actor_type: str,
    actor_id: str,
    action: str,
    entity_id: str | None,
    patient_id: str | None,
    details: dict[str, Any],
    model_id: str | None = None,
    prompt_version: str | None = None,
    source_links: list[dict] | None = None,
) -> None:
    conn.execute(
        "INSERT INTO clinic.audit_log (actor_type, actor_id, action, entity_type, entity_id, "
        "patient_id, details, model_id, prompt_version, source_links) "
        "VALUES (%s, %s, %s, 'qa.answer', %s, %s, %s, %s, %s, %s)",
        (
            actor_type,
            actor_id,
            action,
            entity_id,
            patient_id,
            Jsonb(details),
            model_id,
            prompt_version,
            Jsonb(source_links) if source_links is not None else None,
        ),
    )


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


@dataclass
class QAService:
    models: QAModels | None  # None = AI unavailable (fail closed)
    kv: KV | None
    as_of: Callable[[], dt.date] = dt.date.today
    _open: dict[str, str] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    # ------------------------------------------------------------------ open patient
    def _set_open(self, user_id: str, patient_id: str) -> None:
        with self._lock:
            self._open[user_id] = patient_id
        if self.kv is not None:
            try:
                self.kv.set(OPEN_PREFIX + user_id, patient_id, ex=OPEN_TTL_S)
            except Exception:  # noqa: BLE001, S110 - in-process copy still enforces scope
                pass

    def open_for(self, user_id: str) -> str | None:
        if self.kv is not None:
            try:
                v = self.kv.get(OPEN_PREFIX + user_id)
                if v is not None:
                    return v.decode() if isinstance(v, bytes) else str(v)
            except Exception:  # noqa: BLE001, S110
                pass
        with self._lock:
            return self._open.get(user_id)

    def open_patient(self, conn: psycopg.Connection, user_id: str, patient_id: str) -> dict:
        patient = patient_exists(conn, patient_id)
        if patient is None:
            raise QAError("not_found")
        pid = patient["id"]
        records = load_effective_records(conn, pid)
        m = self.models
        index = build_index(pid, records, m.embed if m else None, self.kv)
        audit(
            conn,
            actor_type="user",
            actor_id=user_id,
            action="qa.patient_opened",
            entity_id=None,
            patient_id=pid,
            details={
                "records": len(records),
                "chunks": len(index.chunks),
                "cached": index.cached,
                "search": index.mode,
            },
        )
        self._set_open(user_id, pid)
        notices = (
            [] if index.mode == "hybrid" else ["Semantic search unavailable: keyword search only."]
        )
        return {
            "patient": {k: patient[k] for k in ("id", "name", "mrn")},
            "records": len(records),
            "chunks": len(index.chunks),
            "cached": index.cached,
            "search": index.mode,
            "notices": notices,
        }

    # ------------------------------------------------------------------ ask
    def ask(
        self,
        connect: Callable[[], psycopg.Connection],
        user_id: str,
        user_role: str,
        patient_id: str,
        question: str,
    ) -> Iterator[tuple[str, dict]]:
        """Yield (event, data): token*, then exactly one of final | error."""
        t0 = time.monotonic()
        answer_id = str(uuid.uuid4())
        question = question.strip()
        if not question or len(question) > 1000:
            yield "error", {"code": "bad_request", "message": "Question must be 1-1000 chars."}
            return
        try:
            pid = str(uuid.UUID(patient_id))
        except ValueError:
            yield "error", {"code": "bad_request", "message": "Bad patient id."}
            return
        if self.open_for(user_id) != pid:
            yield (
                "error",
                {"code": "patient_not_open", "message": "Open this patient before asking."},
            )
            return
        with connect() as conn:
            patient = patient_exists(conn, pid)
            if patient is None:
                yield "error", {"code": "bad_request", "message": "Unknown patient."}
                return
            records = load_effective_records(conn, pid)
            audit(
                conn,
                actor_type="user",
                actor_id=user_id,
                action="qa.question",
                entity_id=answer_id,
                patient_id=pid,
                details={
                    "question": question,
                    "question_sha256": _sha(question),
                    "role": user_role,
                },
            )
        if self.models is None:
            yield from self._fail(connect, answer_id, pid, "llm_unavailable", t0)
            return
        m = self.models
        by_id = {r.id: r for r in records}
        facts = lookups(question, records, self.as_of())
        index = build_index(pid, records, m.embed, self.kv)
        hits, mode = search(index, question, m.embed, m.rerank)
        hit_records: list[Record] = []
        for h in hits:
            if h.chunk.patient_id == pid and h.chunk.record_id in by_id:
                hit_records.append(by_id[h.chunk.record_id])
        ctx = build_context(question, patient, facts, hit_records, by_id)
        strip = MarkerStripper()
        raw: list[str] = []
        first_ms: float | None = None
        try:
            for delta in m.chat.stream(
                ctx.prompt, prompt_version=PROMPT_VERSION, max_tokens=MAX_TOKENS
            ):
                raw.append(delta)
                out = strip.feed(delta)
                if out:
                    if first_ms is None:
                        first_ms = round((time.monotonic() - t0) * 1000, 1)
                    yield "token", {"text": out}
            tail = strip.flush()
            if tail:
                yield "token", {"text": tail}
        except ModelUnavailable:
            yield from self._fail(connect, answer_id, pid, "llm_unavailable", t0)
            return
        checked = check_citations("".join(raw), ctx.refs, pid)
        cited: dict[str, Record] = (
            {} if checked.not_in_record else {r.id: r for c in checked.claims for r in c.citations}
        )
        links = [{"kind": "record", "table": r.table, "ref": r.id} for r in cited.values()]
        if not links:  # "Not in record": the records that were consulted
            links = [
                {"kind": "consulted", "table": r.table, "ref": r.id} for r in ctx.refs.values()
            ] or [{"kind": "patient", "ref": pid}]
        final = {
            "answer_id": answer_id,
            "not_in_record": checked.not_in_record,
            "answer": checked.answer,
            "claims": []
            if checked.not_in_record
            else [
                {
                    "text": c.text,
                    "supported": c.supported,
                    "citations": [
                        {
                            "record_id": r.id,
                            "table": r.table,
                            "label": f"{TABLE_LABEL.get(r.table, r.table)} {r.date}".strip(),
                        }
                        for r in c.citations
                    ],
                }
                for c in checked.claims
            ],
            "removed_citations": checked.removed_citations,
            "flags": checked.flags + ([] if mode == "hybrid" else [f"search_{mode}"]),
            "first_token_ms": first_ms,
        }
        try:
            with connect() as conn:
                audit(
                    conn,
                    actor_type="ai",
                    actor_id="qa.answer",
                    action="qa.answer",
                    entity_id=answer_id,
                    patient_id=pid,
                    model_id="; ".join(f"{k}={v}" for k, v in m.model_ids().items()),
                    prompt_version=PROMPT_VERSION,
                    source_links=links,
                    details={
                        "user_id": user_id,
                        "answer": checked.answer,
                        "raw_sha256": _sha("".join(raw)),
                        "not_in_record": checked.not_in_record,
                        "cited_record_ids": sorted(cited),
                        "unsupported_claims": sum(not c.supported for c in checked.claims),
                        "removed_citations": checked.removed_citations,
                        "flags": final["flags"],
                        "search": mode,
                        "facts": len(facts),
                        "context_refs": len(ctx.refs),
                        "first_token_ms": first_ms,
                        "total_ms": round((time.monotonic() - t0) * 1000, 1),
                    },
                )
        except Exception:  # noqa: BLE001 - no audit, no answer (rule 4)
            yield "error", {"code": "internal", "message": "Answer could not be recorded."}
            return
        yield "final", final

    def _fail(
        self,
        connect: Callable[[], psycopg.Connection],
        answer_id: str,
        pid: str,
        code: str,
        t0: float,
    ) -> Iterator[tuple[str, dict]]:
        try:
            with connect() as conn:
                audit(
                    conn,
                    actor_type="service",
                    actor_id="qa",
                    action="qa.answer_failed",
                    entity_id=answer_id,
                    patient_id=pid,
                    details={"code": code, "total_ms": round((time.monotonic() - t0) * 1000, 1)},
                )
        except Exception:  # noqa: BLE001, S110 - the error is returned either way
            pass
        yield (
            "error",
            {
                "code": code,
                "message": "AI answers are temporarily unavailable. Open the chart directly.",
            },
        )

    # ------------------------------------------------------------------ source record
    def record(
        self, conn: psycopg.Connection, user_id: str, patient_id: str, table: str, record_id: str
    ) -> dict:
        pid = str(uuid.UUID(patient_id))
        rid = str(uuid.UUID(record_id))
        if self.open_for(user_id) != pid:
            raise QAError("patient_not_open")
        for r in load_effective_records(conn, pid):
            if r.id == rid and r.table == table:
                audit(
                    conn,
                    actor_type="user",
                    actor_id=user_id,
                    action="qa.record_viewed",
                    entity_id=rid,
                    patient_id=pid,
                    details={"table": table},
                )
                return {
                    "id": r.id,
                    "table": r.table,
                    "date": r.date,
                    "title": r.title,
                    "text": r.text,
                    "fields": r.fields,
                }
        raise QAError("not_found")


__all__ = ["NOT_IN_RECORD", "QAError", "QAService"]
