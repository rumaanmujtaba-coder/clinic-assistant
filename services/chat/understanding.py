"""What the chat engine and the call brain do with the NLU result (ADR 0040). Shared by both
channels (`ChatEngine` mixes this in; `VoiceBrain` is a `ChatEngine`).

Runs only AFTER the turn's safety checks: the red-flag rules, the classifier and guard B have
already run on the raw words, an escalation has already ended the turn (`_after_escalation`), and
nothing here can lower or close one (rule 2). Every reply is an approved template through the
one outbound gate (rule 1); slot values are minted from database rows.

- An option reference ("the first one", "the 10:30 one", "doosra wala", "the one with Dr
  Akhtar", "Friday wala") is resolved against the offer on the line in code
  (`nlu.resolve_reference`); it then takes the SAME path as pressing that option's key: a free
  time -> the read-back; an appointment -> its cancel / change read-back; a day or kind of
  doctor -> the next step. Nothing is booked, cancelled or moved without the read-back and the
  caller's deterministic "yes" / key 1.
- A "yes" / "no" understood ONLY by the model never answers a read-back: the yes / no question
  is asked again (short).
- Unresolved or low-confidence references, days and doctors -> a clarifying approved template
  ("Which one did you mean?", "Which day did you mean?", "Did you mean Dr X?"), never a guess.
- "cancel the one on the 26th": the verified caller's own appointments are filtered by the day /
  time / doctor said; exactly one -> its read-back; otherwise the list (itself the question).
- Out of scope -> the polite approved refusal; the third in a row -> a person is offered (never
  the same refusal more than twice in a row). Abuse -> one polite warning; again -> staff.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any

from services.chat import nlu
from services.chat.specialty_words import specialty_in
from services.intake import flow
from services.safety.provenance import CLINIC_TZ

OFFER_KINDS = ("slots", "appt_list", "day_choice", "spec_menu")
YES_NO_OFFERS = ("confirm", "cancel_confirm", "change_confirm", "clarify_doctor",
                 "clarify_heard")  # fmt: skip
REF_INTENTS = frozenset({"choose_option", "book_appointment", "cancel_appointment",
                         "reschedule_appointment", "confirm", "other"})  # fmt: skip
OUT_OF_SCOPE = "chat.out_of_scope"
ABUSE_WARNING = "chat.abuse_warning"
CLARIFY_OPTION = "chat.clarify_option"
CLARIFY_DAY = "chat.clarify_day"
CLARIFY_DOCTOR = "chat.clarify_doctor"
NLU_TEMPLATE_KEYS = (OUT_OF_SCOPE, ABUSE_WARNING, CLARIFY_OPTION, CLARIFY_DAY, CLARIFY_DOCTOR)
OUT_OF_SCOPE_IN_ROW = 2  # the same refusal at most twice in a row; the third -> a person
SPEC_LABEL = {
    "general_practice": "general doctor (GP)", "internal_medicine": "internal medicine",
    "paediatrics": "children's doctor", "gynaecology": "women's health", "cardiology": "heart",
    "dermatology": "skin", "ent": "ear, nose and throat", "orthopaedics": "bones and joints",
    "psychiatry": "mental health", "endocrinology": "diabetes and hormones",
    "ophthalmology": "eyes",
}  # fmt: skip
_ORDINALS = {
    1: ("first", "1st", "pehla", "pehle", "pehli", "pahla", "pehla wala", "پہلا", "پہلے", "پہلی",
        "पहला", "पहले", "पहली"),
    2: ("second", "2nd", "doosra", "dusra", "doosre", "dusre", "doosri", "dusri", "دوسرا", "دوسرے",
        "دوسری", "दूसरा", "दूसरे", "दूसरी"),
    3: ("third", "3rd", "teesra", "tisra", "teesre", "teesri", "تیسرا", "تیسرے", "تیسری", "तीसरा",
        "तीसरे", "तीसरी"),
}  # fmt: skip
_ORD = {w: n for n, ws in _ORDINALS.items() for w in ws}
_WORD = re.compile(r"[^\s.,!?؟۔،\"'()]+", re.UNICODE)


def ordinal_in(text: str) -> int | None:
    """The ONE ordinal word in the caller's words (first / doosra / تیسرا ...), else None."""
    found = {_ORD[w] for w in _WORD.findall((text or "").casefold()) if w in _ORD}
    return found.pop() if len(found) == 1 else None


def shortlist(doctors: list[nlu.Doctor], text: str) -> list[nlu.Doctor]:
    """The doctors listed in the prompt. A clinic with more than MAX_DOCTORS: those whose names
    sound most like what was said (never simply the first of the alphabet), in list order."""
    if len(doctors) <= nlu.MAX_DOCTORS:
        return doctors
    from services.speech.drugnames.phonetic import (  # noqa: PLC0415
        phrase_skeleton,
        similarity,
        skeleton,
    )
    from services.voice.provider_match import _name_parts, words  # noqa: PLC0415

    said = words(text)

    def closeness(d: nlu.Doctor) -> float:
        name = _name_parts(d.name)
        whole, last = phrase_skeleton(name), skeleton(name[-1]) if name else ""
        runs = [phrase_skeleton(said[i:j]) for i in range(len(said))
                for j in range(i + 1, min(i + 4, len(said)) + 1)]  # fmt: skip
        return max((max(similarity(r, whole), similarity(r, last)) for r in runs if r),
                   default=0.0)  # fmt: skip

    best = sorted(range(len(doctors)), key=lambda i: (-closeness(doctors[i]), i))
    return [doctors[i] for i in sorted(best[: nlu.MAX_DOCTORS])]


class NluMixin:
    """Mixed into ChatEngine. Uses the engine's send / _reply / _offer / alert / handoff."""

    # -- the state the model sees -----------------------------------------------------------------
    def _doctors(self) -> list[nlu.Doctor]:
        return [nlu.Doctor(str(r[0]), r[1], r[2], r[3]) for r in self.conn.execute(  # type: ignore[attr-defined]
            "SELECT id, display_name, display_name_ur, specialty FROM clinic.providers "
            "WHERE active ORDER BY display_name"
        ).fetchall()]  # fmt: skip

    def _slot_options(self, slot_ids: list[str]) -> list[nlu.Option]:
        ids = [uuid.UUID(s) for s in slot_ids]
        rows = {str(r[0]): r for r in self.conn.execute(  # type: ignore[attr-defined]
            "SELECT s.id, s.starts_at, p.id, p.display_name FROM clinic.slots s "
            "JOIN clinic.providers p ON p.id = s.provider_id WHERE s.id = ANY(%s)", (ids,),
        ).fetchall()}  # fmt: skip
        out = []
        for sid in slot_ids:
            r = rows.get(sid)
            if r is not None:
                loc = r[1].astimezone(CLINIC_TZ)
                out.append(nlu.Option(sid, f"{loc:%a %d %b %H:%M}, {r[3]}", r[1], str(r[2])))
        return out

    def _appt_options(self, appt_ids: list[str] | None = None) -> list[nlu.Option]:
        if getattr(self, "verified", None) is None:
            return []
        rows = self.conn.execute(  # type: ignore[attr-defined]
            "SELECT a.id, s.starts_at, p.id, p.display_name FROM clinic.appointments a "
            "JOIN clinic.slots s ON s.id = a.slot_id JOIN clinic.providers p "
            "ON p.id = s.provider_id WHERE a.patient_id = %s AND a.status = 'booked' "
            "AND s.starts_at > now() ORDER BY s.starts_at, a.id",
            (self.verified,),  # type: ignore[attr-defined]
        ).fetchall()
        by_id = {str(r[0]): r for r in rows}
        order = appt_ids if appt_ids is not None else list(by_id)
        out = []
        for aid in order:
            r = by_id.get(aid)  # only the verified caller's own (anything else is dropped)
            if r is not None:
                loc = r[1].astimezone(CLINIC_TZ)
                out.append(nlu.Option(aid, f"appointment {loc:%a %d %b %H:%M}, {r[3]}", r[1],
                                      str(r[2])))  # fmt: skip
        return out

    def _offer_options(self, offer: tuple[str, dict] | None) -> list[nlu.Option]:
        if not offer or offer[0] not in OFFER_KINDS:
            return []
        kind, p = offer
        try:
            if kind == "slots":
                return self._slot_options([s["slot_id"] for s in p.get("slots") or []])
            if kind == "appt_list":
                return self._appt_options(list(p.get("ids") or []))
            if kind == "day_choice":
                days = [dt.date.fromisoformat(d) for d in p.get("days") or []]
                return [nlu.Option(d.isoformat(), f"{d:%A %d %B}", day=d) for d in days]
            if kind == "spec_menu":
                return [nlu.Option(s, SPEC_LABEL.get(s, s)) for s in p.get("specs") or []]
        except (KeyError, ValueError, TypeError):
            return []
        return []

    def _nlu_state(self, offer: tuple[str, dict] | None, question: str | None,
                   text: str = "") -> nlu.CallState:  # fmt: skip
        """Built before the model call (database reads stay out of the worker thread)."""
        try:
            opts = tuple(self._offer_options(offer))
            appts = () if offer and offer[0] == "appt_list" else tuple(self._appt_options())
            return nlu.CallState(question, offer[0] if offer else None, opts,
                                 tuple(shortlist(self._doctors(), text)), appts)  # fmt: skip
        except Exception:  # noqa: BLE001 - no state = the model sees the words only
            return nlu.CallState(question)

    # -- acting on it -----------------------------------------------------------------------------
    def _nlu_act(self, o: Any, offer: tuple[str, dict] | None, language: str,
                 res: Any, state: nlu.CallState | None) -> bool:  # fmt: skip
        """True if the NLU result was handled here; False -> the intent's normal action."""
        if not isinstance(o, nlu.NluOutcome):
            return False
        i = o.intent or "other"
        text = getattr(self, "_nlu_text", "") or ""
        self._nlu_provider = None
        if (i in ("other", "choose_option", "confirm") and (o.slots or {}).get("date")
                and self._recent_assistant_keys(1) == [self.template_for(CLARIFY_DAY)]):  # type: ignore[attr-defined]  # fmt: skip
            # the answer to "Which day did you mean?": the booking with that day
            from dataclasses import replace  # noqa: PLC0415

            o, i = replace(o, intent="book_appointment"), "book_appointment"
            if self._doctor_named(text, o, state, ask=True, language=language,
                                  res=res) == "asked":  # fmt: skip
                return True
            self._act(o, language, res)  # type: ignore[attr-defined]
            return True
        if offer and offer[0] in YES_NO_OFFERS and i in ("confirm", "deny"):
            # A yes / no only the model heard never confirms (wrong-action rate 0): asked again.
            res.action = "nlu_reask_yes_no"
            self._nlu_reask_yes_no(offer, language, res)
            return True
        if offer and offer[0] in OFFER_KINDS and i in REF_INTENTS:
            opts = self._offer_options(offer)
            prov = self._doctor_named(text, o, state, ask=False)
            ref = nlu.resolve_reference(o, opts, provider_id=prov, ordinal=ordinal_in(text))
            if ref.status == "ok" and ref.ref is not None:
                c = self._constrained_for(offer, ref.ref, i)
                if c is not None:
                    res.action = "nlu_reference"
                    self._do_constrained(c, language, res)  # type: ignore[attr-defined]
                    return True
            if ref.status == "clarify" or (i == "choose_option" and ref.status == "none"):
                self._clarify_option(offer, language, res)
                return True
        if i in ("choose_option", "other", "confirm", "faq_services") and specialty_in(text) and (
                offer is None or offer[0] == "menu"):  # fmt: skip
            # "skin doctor" / "bachon ka doctor" with nothing else on the line: a booking
            from dataclasses import replace  # noqa: PLC0415

            o, i = replace(o, intent="book_appointment"), "book_appointment"
            self._act(o, language, res)  # type: ignore[attr-defined]
            return True
        if i == "choose_option":
            self._not_understood(language, res)  # type: ignore[attr-defined]
            return True
        if i == "out_of_scope":
            self._out_of_scope(language, res)
            self._keep_offer(offer, res)
            return True
        if i == "abusive":
            self._abusive(language, res)
            if res.action == "abuse_warning":
                self._keep_offer(offer, res)
            return True
        if i == "repeat":
            res.action = "repeat"
            if offer is not None:
                self._reask(offer, False, language, res)  # type: ignore[attr-defined]
            else:
                self._repeat_menu(language, res)
            return True
        if i == "list_appointments":
            self._appt_action = None
            if getattr(self, "verified", None) is None:
                res.action = "list_appointments"
                self._need_verified(language, res)  # type: ignore[attr-defined]
            else:
                self._appointments(None, language, res)  # type: ignore[attr-defined]
            return True
        if i in ("book_appointment", "reschedule_appointment"):
            if self._clarify_day_needed(o):
                self._clarify_day(language, res)
                return True
            if self._doctor_named(text, o, state, ask=True, language=language, res=res) == "asked":
                return True
        if i in ("cancel_appointment", "reschedule_appointment"):
            self._appt_hint = o  # used by _appointments to pick the one the caller described
        return False

    def _constrained_for(self, offer: tuple[str, dict], ref: str,
                         intent: str) -> tuple[str, Any] | None:  # fmt: skip
        kind, p = offer
        if kind == "slots":
            slot = next((s for s in p.get("slots") or [] if s.get("slot_id") == ref), None)
            if slot is None:
                return None
            extra = {k: p[k] for k in ("reschedule_of", "query", "offset") if p.get(k) is not None}
            return ("slot", {**slot, **extra})
        if kind == "appt_list":
            if ref not in (p.get("ids") or []):
                return None
            by_intent = {"cancel_appointment": "cancel", "reschedule_appointment": "change"}
            action = p.get("action") or by_intent.get(intent)
            return ("appt_pick", {"appointment_id": ref, "action": action})
        if kind == "day_choice":
            if ref not in (p.get("days") or []):
                return None
            return ("day_pick", {"query": {**(p.get("query") or {}), "date": ref}})
        if kind == "spec_menu":
            return ("spec_pick", {"specialty": ref}) if ref in (p.get("specs") or []) else None
        return None

    # -- doctors ----------------------------------------------------------------------------------
    def _doctor_named(self, text: str, o: Any, state: nlu.CallState | None, *, ask: bool,
                      language: str = "en", res: Any = None) -> str | None:  # fmt: skip
        """The provider id the caller named (phonetic match combined with the model's choice).
        With `ask`, a doubtful one is asked back ("Did you mean Dr X?") and "asked" returned."""
        from services.voice.provider_match import Provider, best_provider  # noqa: PLC0415

        doctors = list(state.doctors) if state and state.doctors else self._doctors()
        pid, score = best_provider(text, [Provider(uuid.UUID(d.id), d.name, d.name_ur)
                                          for d in doctors])  # fmt: skip
        r = nlu.resolve_doctor((str(pid) if pid else None, score), o, doctors)
        if r.status == "ok":
            self._nlu_provider = r.ref
            return r.ref
        if r.status == "clarify" and ask and r.ref is not None:
            self._clarify_doctor(r.ref, o, language, res)
            return "asked"
        return None

    def _clarify_doctor(self, provider_id: str, o: Any, language: str, res: Any) -> None:
        """'Did you mean Dr X?' (the name read from the provider list). Yes -> the request with
        that doctor; no -> the request without a doctor. Until approved: without a doctor."""
        name = next((d.name for d in self._doctors() if d.id == provider_id), None)
        res.action = "clarify_doctor"
        if name is None or not self._send_clarify_doctor(provider_id, name, language, res):
            self._nlu_provider = None
            res.action = "nlu_doctor_skipped"
            self._act(o, language, res)  # type: ignore[attr-defined]
            return
        q = {k: v for k, v in (o.slots or {}).items() if k in ("date", "specialty", "week")}
        self._offer("clarify_doctor", {"provider_id": provider_id, "intent": o.intent,  # type: ignore[attr-defined]
                                       "query": q})  # fmt: skip

    def _send_clarify_doctor(self, provider_id: str, name: str, language: str, res: Any) -> bool:
        """Chat: slot-free text + the doctor's name in a card from the provider list."""
        if not self.send(CLARIFY_DOCTOR, language).allowed:  # type: ignore[attr-defined]
            return False
        res.ui = {"kind": "doctor_confirm", "doctor": name, "options": ["1", "2"]}
        return True

    def _clarify_doctor_answer(self, answer: str, payload: dict, language: str, res: Any) -> None:
        from services.chat.intent import IntentOutcome  # noqa: PLC0415

        q = dict(payload.get("query") or {})
        self._nlu_provider = payload["provider_id"] if answer == "yes" else None
        res.action = f"clarify_doctor_{answer}"
        o = IntentOutcome("ok", payload.get("intent") or "book_appointment", q, None,
                          "nlu-clarified", nlu.PROMPT_VERSION)  # fmt: skip
        self._act(o, language, res)  # type: ignore[attr-defined]

    # -- days and options -------------------------------------------------------------------------
    @staticmethod
    def _clarify_day_needed(o: Any) -> bool:
        """The caller named a day the code could not pin down (an impossible date, or a day said
        with low confidence and not found by the deterministic parser)."""
        e = getattr(o, "date_expr", None)
        if e is None or e.kind == "none" or (o.slots or {}).get("date"):
            return False
        return True

    def _clarify_day(self, language: str, res: Any) -> None:
        res.action = "clarify_day"
        self._reply(CLARIFY_DAY, language, res)  # type: ignore[attr-defined]

    def _clarify_option(self, offer: tuple[str, dict], language: str, res: Any) -> None:
        """'Which one did you mean?': the question on the line stays open (the options are not
        read again; chat shows them again)."""
        res.action = "clarify_option"
        self._send_clarify_option(offer, language, res)

    def _send_clarify_option(self, offer: tuple[str, dict], language: str, res: Any) -> None:
        if not self.send(CLARIFY_OPTION, language).allowed:  # type: ignore[attr-defined]
            self._reask(offer, False, language, res)  # type: ignore[attr-defined]
            return
        kind, p = offer
        if kind == "slots":
            res.ui = {"kind": "slots", "slots": p.get("slots") or []}
        elif kind == "appt_list":
            res.ui = {"kind": "appointments", "more": bool(p.get("more")),
                      "appointments": [a for a in self._upcoming()  # type: ignore[attr-defined]
                                       if a["appointment_id"] in (p.get("ids") or [])]}  # fmt: skip
        self._offer(kind, p)  # type: ignore[attr-defined]

    def _nlu_reask_yes_no(self, offer: tuple[str, dict], language: str, res: Any) -> None:
        self._reask(offer, False, language, res)  # type: ignore[attr-defined]

    def _pick_described(self, appts: list[dict]) -> str | None:
        """'cancel the one on the 26th': the ONE own appointment matching what was said."""
        o = getattr(self, "_appt_hint", None)
        self._appt_hint = None
        if not isinstance(o, nlu.NluOutcome) or len(appts) < 2:
            return None
        opts = self._appt_options([a["appointment_id"] for a in appts])
        text = getattr(self, "_nlu_text", "") or ""
        prov = self._doctor_named(text, o, None, ask=False)
        o2 = o if (o.option_ref in {x.ref for x in opts}) else _without_option(o)
        r = nlu.resolve_reference(o2, opts, provider_id=prov, ordinal=None)
        if r.status == "ok" and r.ref is not None and (o2.option_ref is not None or (
                o.slots or {}).get("date") or (o.slots or {}).get("time") or prov):  # fmt: skip
            return r.ref
        return None

    # -- out of scope and abuse -------------------------------------------------------------------
    def _recent_assistant_keys(self, n: int) -> list[str | None]:
        return [r[0] for r in self.conn.execute(  # type: ignore[attr-defined]
            "SELECT template_key FROM clinic.chat_messages WHERE conversation_id = %s "
            "AND role = 'assistant' ORDER BY id DESC LIMIT %s", (self.conv.id, n),  # type: ignore[attr-defined]
        ).fetchall()]  # fmt: skip

    def _out_of_scope(self, language: str, res: Any) -> None:
        key = self.template_for(OUT_OF_SCOPE)  # type: ignore[attr-defined]
        recent = self._recent_assistant_keys(OUT_OF_SCOPE_IN_ROW)
        if len(recent) == OUT_OF_SCOPE_IN_ROW and all(k == key for k in recent):
            res.action = "out_of_scope_handoff"
            self.alert("chat_ai_unavailable", "review", ("nlu.out_of_scope_repeat",))  # type: ignore[attr-defined]
            self.send("safety.handoff_offer", language)  # type: ignore[attr-defined]
            return
        res.action = "out_of_scope"
        if not self.send(OUT_OF_SCOPE, language).allowed:  # type: ignore[attr-defined]
            self._not_understood(language, res)  # type: ignore[attr-defined]  # until approved

    def _abusive(self, language: str, res: Any) -> None:
        key = self.template_for(ABUSE_WARNING)  # type: ignore[attr-defined]
        warned = self.conn.execute(  # type: ignore[attr-defined]
            "SELECT 1 FROM clinic.chat_messages WHERE conversation_id = %s AND role = 'assistant' "
            "AND template_key = %s LIMIT 1", (self.conv.id, key),  # type: ignore[attr-defined]
        ).fetchone()  # fmt: skip
        if warned is None and self.send(ABUSE_WARNING, language).allowed:  # type: ignore[attr-defined]
            res.action = "abuse_warning"
            return
        res.action = "abuse_handoff"
        self.alert("chat_human_requested", "review", ("nlu.abusive",))  # type: ignore[attr-defined]
        self._request_human(language, res)  # type: ignore[attr-defined]
        res.action = "abuse_handoff"

    def _keep_offer(self, offer: tuple[str, dict] | None, res: Any) -> None:
        """Chat: the question on the line stays open after a polite refusal (the call keeps it
        through its transparent keys)."""
        if (offer is not None and getattr(self, "channel", "chat") == "chat"
                and res.action in ("out_of_scope", "abuse_warning")):  # fmt: skip
            self._offer(*offer)  # type: ignore[attr-defined]

    def _repeat_menu(self, language: str, res: Any) -> None:
        self._reply("chat.menu", language, res)  # type: ignore[attr-defined]
        if res.action != "handoff":
            res.ui = {"kind": "menu"}


def _without_option(o: nlu.NluOutcome) -> nlu.NluOutcome:
    from dataclasses import replace  # noqa: PLC0415

    return replace(o, option_ref=None)


def clarify_doctor_answer(text: str) -> str | None:
    """yes / no to "Did you mean Dr X?" (deterministic, like every read-back)."""
    from services.voice import choices  # noqa: PLC0415

    t = (flow.normalise_reply(text) or "").strip()
    yn = flow.match_question(text, flow.INTAKE_OFFER) or choices.yes_no(text)
    if yn is None and t in ("1", "۱"):
        return "yes"
    if yn is None and t in ("2", "۲"):
        return "no"
    return yn
