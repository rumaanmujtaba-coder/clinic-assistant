"""Operations and AI-quality metrics from tables the backend role (clinic_app) may SELECT.

Counts, durations and ids only: no query here selects message text, names, MRNs, phone numbers,
dates of birth or free-text reasons of patients. Periods are clinic-local (PKT, no DST):
`today` = local midnight to now; `week` = local Monday 00:00 to now.

Definitions (also returned by the API so the page can show them):
- appointments: by the slot's start time within the calendar day / week, per current status;
- cancellations: `cancelled_at` within the period; no-shows: status `no_show`, slot within period;
- waitlist offers: `offered_at` within the period; acceptances: accepted, `responded_at` within;
- chat volume: conversations created + patient messages within the period;
- staff takeovers: takeover events (`chat_mode_events.mode = 'human'`) within the period;
- escalations by route: `escalations.severity` (emergency / urgent / review) raised within;
- time to first staff action: from `raised_at` to the earliest of a red-flag alert action
  (take over / assign clinician / call patient), a takeover of the same chat after it was raised,
  or a clinician's resolution. Escalations with none yet are counted as `awaiting`.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from services.safety.provenance import CLINIC_TZ

ROUTES = ("emergency", "urgent", "review")
FAILSAFE_KINDS = (
    "ai_check_unavailable",
    "chat_ai_unavailable",
    "inbound_blocked",
    "inbound_blocked_health",
    "chat_guard_repeat",
)
HANDOFF_REASONS = ("timeout", "queue_full", "unavailable", "guard_flag", "error", "other")

DEFINITIONS = {
    "appointments": "Appointments whose slot starts in the period, by current status.",
    "cancellations": "Appointments cancelled in the period.",
    "no_shows": "Appointments in the period marked no-show.",
    "waitlist": "Offers made in the period; acceptances answered in the period.",
    "chat": "Conversations started and patient messages received in the period.",
    "takeovers": "Staff takeovers of a chat in the period.",
    "escalations": "Escalations raised in the period, by route (severity).",
    "first_action": (
        "Raised to the first red-flag alert action, takeover of the same chat or clinician "
        "resolution; open ones without any action are 'awaiting'."
    ),
}


def periods(now: dt.datetime) -> dict[str, tuple[dt.datetime, dt.datetime, dt.datetime]]:
    """(start, now, end of the calendar period) for today and this week, clinic-local."""
    local = now.astimezone(CLINIC_TZ)
    midnight = dt.datetime.combine(local.date(), dt.time(0, 0), CLINIC_TZ)
    monday = midnight - dt.timedelta(days=local.weekday())
    return {
        "today": (midnight, now, midnight + dt.timedelta(days=1)),
        "week": (monday, now, monday + dt.timedelta(days=7)),
    }


async def _one(session: AsyncSession, sql: str, **params: Any) -> Any:
    return (await session.execute(text(sql), params)).one()


async def _period_ops(
    session: AsyncSession, start: dt.datetime, end: dt.datetime, period_end: dt.datetime
) -> dict:
    p = {"s": start, "e": end}
    a = await _one(
        session,
        """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE a.status = 'booked') AS booked,
               count(*) FILTER (WHERE a.status = 'completed') AS completed,
               count(*) FILTER (WHERE a.status = 'cancelled') AS cancelled,
               count(*) FILTER (WHERE a.status = 'no_show') AS no_show
          FROM clinic.appointments a JOIN clinic.slots s ON s.id = a.slot_id
         WHERE s.starts_at >= :s AND s.starts_at < :pe
        """,
        s=start,
        pe=period_end,
    )
    # Scheduled appointments use the end of the clinic day / week, not "now" (appointments later
    # today are today's); events (cancellations, offers, chats, escalations) are counted to now.
    cancel = await _one(
        session,
        "SELECT count(*) FROM clinic.appointments WHERE cancelled_at >= :s AND cancelled_at < :e",
        **p,
    )
    w = await _one(
        session,
        """
        SELECT (SELECT count(*) FROM clinic.waitlist_offers
                 WHERE offered_at >= :s AND offered_at < :e) AS offers,
               (SELECT count(*) FROM clinic.waitlist_offers
                 WHERE status = 'accepted' AND responded_at >= :s AND responded_at < :e)
                 AS accepted
        """,
        **p,
    )
    c = await _one(
        session,
        """
        SELECT (SELECT count(*) FROM clinic.chat_conversations
                 WHERE created_at >= :s AND created_at < :e) AS conversations,
               (SELECT count(*) FROM clinic.chat_messages
                 WHERE role = 'patient' AND created_at >= :s AND created_at < :e)
                 AS patient_messages,
               (SELECT count(*) FROM clinic.chat_mode_events
                 WHERE mode = 'human' AND created_at >= :s AND created_at < :e) AS takeovers
        """,
        **p,
    )
    esc_rows = (
        await session.execute(
            text(
                "SELECT severity, count(*) FROM clinic.escalations "
                "WHERE raised_at >= :s AND raised_at < :e GROUP BY severity"
            ),
            p,
        )
    ).all()
    esc = dict.fromkeys(ROUTES, 0) | {r[0]: int(r[1]) for r in esc_rows}
    return {
        "appointments": {
            "total": a.total,
            "booked": a.booked,
            "completed": a.completed,
            "cancelled": a.cancelled,
            "no_show": a.no_show,
        },
        "cancellations": cancel[0],
        "no_shows": a.no_show,
        "waitlist": {"offers": w.offers, "accepted": w.accepted},
        "chat": {"conversations": c.conversations, "patient_messages": c.patient_messages},
        "takeovers": c.takeovers,
        "escalations": esc,
        "first_action": await first_action(session, start, end),
    }


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    # nearest-rank percentile: the smallest value with at least q of the data at or below it
    k = max(1, -(-int(q * 100) * len(s) // 100))
    return round(s[min(k, len(s)) - 1], 1)


async def first_action(session: AsyncSession, start: dt.datetime, end: dt.datetime) -> dict:
    rows = (
        await session.execute(
            text(
                """
                SELECT e.severity,
                       EXTRACT(EPOCH FROM (LEAST(
                         (SELECT min(aa.created_at) FROM clinic.alert_actions aa
                           WHERE aa.escalation_id = e.id),
                         (SELECT min(m.created_at) FROM clinic.chat_mode_events m
                            JOIN clinic.chat_conversations cc ON cc.id = m.conversation_id
                           WHERE cc.ref = e.conversation_ref AND m.mode = 'human'
                             AND m.created_at >= e.raised_at),
                         (SELECT r.resolved_at FROM clinic.escalation_resolutions r
                           WHERE r.escalation_id = e.id)
                       ) - e.raised_at))::float8 AS secs
                  FROM clinic.escalations e
                 WHERE e.raised_at >= :s AND e.raised_at < :e
                """
            ),
            {"s": start, "e": end},
        )
    ).all()
    out: dict[str, Any] = {}
    for route in (*ROUTES, "all"):
        sel = [r for r in rows if route == "all" or r[0] == route]
        secs = [max(0.0, float(r[1])) for r in sel if r[1] is not None]
        out[route] = {
            "escalations": len(sel),
            "actioned": len(secs),
            "awaiting": len(sel) - len(secs),
            "median_s": _pct(secs, 0.5),
            "p90_s": _pct(secs, 0.9),
            "max_s": round(max(secs), 1) if secs else None,
        }
    return out


async def operations(session: AsyncSession, now: dt.datetime) -> dict:
    out: dict[str, Any] = {"definitions": DEFINITIONS, "timezone": "PKT (UTC+05:00)"}
    for name, (start, end, period_end) in periods(now).items():
        out[name] = {"from": start.isoformat(), "to": end.isoformat()}
        out[name] |= await _period_ops(session, start, end, period_end)
    open_now = await _one(
        session,
        "SELECT count(*) FILTER (WHERE severity = 'emergency'), "
        "count(*) FILTER (WHERE severity = 'urgent'), count(*) FILTER (WHERE severity = 'review') "
        "FROM clinic.escalation_status WHERE is_open",
    )
    out["open_escalations"] = dict(zip(ROUTES, (int(x) for x in open_now), strict=True))
    return out


# -- AI quality -----------------------------------------------------------------------------------


def handoff_reason(codes: list[str]) -> str:
    """Classify a fail-safe hand-off by its reason codes (most specific first)."""
    c = [x.lower() for x in codes]
    if any("queue_full" in x or "queue_rejected" in x for x in c):
        return "queue_full"
    if any("timeout" in x for x in c):
        return "timeout"
    if any("unavailable" in x or "breaker" in x or "call_failed" in x for x in c):
        return "unavailable"
    if any(
        x in ("inbound.unsafe", "inbound.controversial", "inbound.repeat_flag")
        or x.startswith("chat.blocked.")
        for x in c
    ):
        return "guard_flag"
    if any(x.endswith(".error") or "unparseable" in x or "turn_error" in x for x in c):
        return "error"
    return "other"


def _day(ts: dt.datetime) -> str:
    return ts.astimezone(CLINIC_TZ).date().isoformat()


def _days(now: dt.datetime, n: int) -> list[str]:
    today = now.astimezone(CLINIC_TZ).date()
    return [(today - dt.timedelta(days=i)).isoformat() for i in range(n - 1, -1, -1)]


async def ai_quality(session: AsyncSession, now: dt.datetime, days: int = 14) -> dict:
    since = dt.datetime.combine(
        now.astimezone(CLINIC_TZ).date() - dt.timedelta(days=days - 1), dt.time(0, 0), CLINIC_TZ
    )
    p = {"s": since, "e": now}
    day_list = _days(now, days)

    # Escalations by source per day: `classifier` = the classifier raised it, `uncertainty` =
    # a classifier/guard fault escalated (fail safe), `guard` = guard B + health content.
    esc: dict[str, dict[str, int]] = {d: {} for d in day_list}
    for raised, source in (
        await session.execute(
            text(
                "SELECT raised_at, source FROM clinic.escalations "
                "WHERE raised_at >= :s AND raised_at < :e"
            ),
            p,
        )
    ).all():
        bucket = esc.setdefault(_day(raised), {})
        bucket[source] = bucket.get(source, 0) + 1

    flags = {d: {"unsafe": 0, "controversial": 0} for d in day_list}
    flag_actions: dict[str, int] = {}
    for created, label, action in (
        await session.execute(
            text(
                "SELECT created_at, label, action FROM clinic.chat_guard_flags "
                "WHERE created_at >= :s AND created_at < :e"
            ),
            p,
        )
    ).all():
        flags.setdefault(_day(created), {"unsafe": 0, "controversial": 0})[label] += 1
        flag_actions[action] = flag_actions.get(action, 0) + 1

    handoffs = {d: dict.fromkeys(HANDOFF_REASONS, 0) for d in day_list}
    totals = dict.fromkeys(HANDOFF_REASONS, 0)
    for created, codes in (
        await session.execute(
            text(
                "SELECT created_at, reason_codes FROM clinic.staff_alerts "
                "WHERE kind = ANY(:k) AND created_at >= :s AND created_at < :e"
            ),
            {**p, "k": list(FAILSAFE_KINDS)},
        )
    ).all():
        reason = handoff_reason(list(codes))
        handoffs.setdefault(_day(created), dict.fromkeys(HANDOFF_REASONS, 0))[reason] += 1
        totals[reason] += 1

    return {
        "window": {"from": since.isoformat(), "to": now.isoformat(), "days": days},
        "escalations_by_source": [{"day": d, **esc[d]} for d in day_list],
        "guard_b_flags": [{"day": d, **flags[d]} for d in day_list],
        "guard_b_flag_actions": flag_actions,
        "failsafe_handoffs": {
            "by_day": [{"day": d, **handoffs[d]} for d in day_list],
            "totals": totals,
        },
        "templates": await templates(session),
    }


async def templates(session: AsyncSession) -> dict:
    states = dict(
        (
            await session.execute(
                text("SELECT state, count(*) FROM clinic.template_versions GROUP BY state")
            )
        ).all()
    )
    effective = (
        await session.execute(
            text(
                "SELECT count(*) FROM clinic.template_versions tv WHERE tv.state = 'approved' "
                "AND clinic.template_version_effective(tv.id)"
            )
        )
    ).scalar_one()
    recent = [
        {
            "key": r.key,
            "version": r.version,
            "approved_at": r.approved_at.isoformat() if r.approved_at else None,
            "approval_basis": r.approval_basis,
            "guard_model_id": r.guard_model_id,
        }
        for r in (
            await session.execute(
                text(
                    "SELECT t.key, tv.version, tv.approved_at, tv.approval_basis, "
                    "tv.guard_model_id FROM clinic.template_versions tv "
                    "JOIN clinic.templates t ON t.id = tv.template_id "
                    "WHERE tv.approved_at IS NOT NULL ORDER BY tv.approved_at DESC LIMIT 20"
                )
            )
        ).all()
    ]
    # Overrides and withdrawals: staff usernames and the owner's written justification are shown
    # (they are listed in the safety case and every eval report); no patient data is involved.
    overrides = [
        {
            "key": r.key,
            "version": r.version,
            "kind": r.kind,
            "approver": r.username,
            "approver_role": r.approver_role,
            "at": r.created_at.isoformat(),
            "justification": r.justification,
            "independence": r.independence,
            "approver_active": r.is_active,
            "superseded": r.superseded,
            "effective": r.effective,
        }
        for r in (
            await session.execute(
                text(
                    """
                    WITH o AS (
                      SELECT id, template_version_id, approver_id, approver_role, created_at,
                             justification, 'two_person' AS kind, NULL::text AS independence
                        FROM clinic.template_guard_overrides
                      UNION ALL
                      SELECT id, template_version_id, approver_id, approver_role, created_at,
                             justification, 'single_owner', independence
                        FROM clinic.template_single_owner_overrides)
                    SELECT t.key, tv.version, o.kind, u.username, o.approver_role, o.created_at,
                           o.justification, o.independence, u.is_active,
                           s.override_id IS NOT NULL AS superseded,
                           clinic.template_version_effective(tv.id) AS effective
                      FROM o
                      JOIN clinic.template_versions tv ON tv.id = o.template_version_id
                      JOIN clinic.templates t ON t.id = tv.template_id
                      JOIN clinic.users u ON u.id = o.approver_id
                      LEFT JOIN clinic.template_override_supersessions s
                        ON s.override_id = o.id
                     ORDER BY o.created_at
                    """
                )
            )
        ).all()
    ]
    withdrawals = [
        {
            "key": r.key,
            "version": r.version,
            "by": r.username,
            "by_role": r.withdrawn_by_role,
            "at": r.created_at.isoformat(),
            "reason": r.reason,
        }
        for r in (
            await session.execute(
                text(
                    "SELECT t.key, tv.version, u.username, w.withdrawn_by_role, w.created_at, "
                    "w.reason FROM clinic.template_approval_withdrawals w "
                    "JOIN clinic.template_versions tv ON tv.id = w.template_version_id "
                    "JOIN clinic.templates t ON t.id = tv.template_id "
                    "JOIN clinic.users u ON u.id = w.withdrawn_by ORDER BY w.created_at"
                )
            )
        ).all()
    ]
    return {
        "states": {k: int(v) for k, v in states.items()},
        "effective": int(effective),
        "recent_approvals": recent,
        "overrides": overrides,
        "withdrawals": withdrawals,
    }
