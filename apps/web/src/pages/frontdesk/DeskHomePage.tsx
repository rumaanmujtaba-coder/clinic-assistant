import { useCallback } from "react";
import { listChats } from "../../api/chat";
import { getCallbacks, getOutbox, getQueue, getSchedule, getWaitlist } from "../../api/frontdesk";
import type { ProviderSchedule } from "../../api/types";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { StatusBadge } from "../../components/StatusBadge";
import { useLoad } from "../../components/useLoad";
import { Rows, Widget } from "../../components/Widget";
import { fmtTime, isolate, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { chatsNeedingStaff, redFlagGroups } from "../../layouts/deskCounts";
import { EscalationBanner } from "./EscalationBanner";
import { UrgencyBadge, useStaffToken } from "./shared";

const FRONT = "/staff/frontdesk";
const EVERY = 10_000;

/** Booked appointments still to come today, in time order. */
export function nextBooked(schedule: ProviderSchedule[], now = Date.now()) {
  return schedule
    .flatMap((p) => p.slots.filter((s) => s.appointment?.status === "booked" && new Date(s.ends_at).getTime() > now).map((s) => ({ ...s, provider: p.provider_name })))
    .sort((a, b) => a.starts_at.localeCompare(b.starts_at));
}

// Front-desk home: what is waiting, from the same lists as the full pages; every card opens its page.
// Unhandled red flags keep their full banner here too, above everything (H17-C2).
export function DeskHomePage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const queue = useLoad(useCallback(() => getQueue(token), [token]), EVERY);
  const chats = useLoad(useCallback(() => listChats(token), [token]), EVERY);
  const callbacks = useLoad(useCallback(() => getCallbacks(token), [token]), EVERY);
  const schedule = useLoad(useCallback(() => getSchedule(token, todayLocal()), [token]), 60_000);
  const waitlist = useLoad(useCallback(() => getWaitlist(token), [token]), 60_000);
  const sms = useLoad(useCallback(() => getOutbox(token), [token]), 60_000);

  const flags = redFlagGroups(queue.data ?? []);
  const unhandled = redFlagGroups((queue.data ?? []).filter((i) => i.acknowledged === false));
  const waiting = chatsNeedingStaff(chats.data ?? []);
  const next = nextBooked(schedule.data ?? []);
  const offers = (waitlist.data ?? []).filter((w) => w.offer);
  const time = (iso: string) => <bdi className="tnum">{fmtTime(iso, lang)}</bdi>;

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("home.desk.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} onClick={() => [queue, chats, callbacks, schedule, waitlist, sms].forEach((l) => l.reload())}>
          {t("fd.refresh")}
        </Button>
      </div>
      {unhandled.map((g) => (
        <EscalationBanner key={g.key} group={g} onDone={queue.reload} />
      ))}
      <div className="bento">
        <Widget to={`${FRONT}/queue`} icon="flag" title={t("home.desk.redFlags")} count={flags.length} state={queue.state} empty={flags.length === 0 ? t("home.desk.redFlags.none") : undefined} flag={flags.length > 0 && <StatusBadge kind="redFlag" />} testId="w-flags">
          <Rows>
            {flags.slice(0, 3).map((g) => (
              <li key={g.key}>
                <span dir="auto">{g.patient ?? t("fd.redflag.unverified")}</span>
                {time(g.raisedAt)}
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${FRONT}/conversations`} icon="chats" title={t("home.desk.chats")} count={waiting.length} state={chats.state} empty={waiting.length === 0 ? t("home.desk.chats.none") : undefined} testId="w-chats">
          <Rows>
            {waiting.slice(0, 3).map((c) => (
              <li key={c.id}>
                <span dir="auto">{c.patient_name ?? t("fd.redflag.unverified")}</span>
                <UrgencyBadge level={c.urgency} />
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${FRONT}/callbacks`} icon="callback" title={t("home.desk.callbacks")} count={callbacks.data?.length} state={callbacks.state} empty={callbacks.data?.length === 0 ? t("fd.cb.empty") : undefined} testId="w-callbacks">
          <Rows>
            {callbacks.data?.slice(0, 3).map((c) => (
              <li key={c.id}>
                <span>{t(`fd.cb.reason.${c.reason}` as MessageKey)}</span>
                {time(c.created_at)}
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${FRONT}/schedule`} icon="calendar" title={t("home.desk.schedule")} count={next.length} state={schedule.state} empty={next.length === 0 ? t("home.desk.schedule.none") : undefined} wide testId="w-schedule">
          <Rows>
            {next.slice(0, 5).map((s) => (
              <li key={s.slot_id}>
                <strong>{time(s.starts_at)}</strong>
                <span className="grow" dir="auto">{s.appointment!.patient_name}</span>
                <span className="muted" dir="auto">{s.provider}</span>
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${FRONT}/waitlist`} icon="hourglass" title={t("home.desk.offers")} count={offers.length} state={waitlist.state} empty={offers.length === 0 ? t("home.desk.offers.none") : undefined} testId="w-offers">
          <Rows>
            {offers.slice(0, 3).map((w) => (
              <li key={w.id}>
                <span dir="auto">{w.patient_name}</span>
                <span className="muted">{t("home.desk.offerUntil", { time: isolate(fmtTime(w.offer!.expires_at, lang)) })}</span>
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${FRONT}/outbox`} icon="sms" title={t("home.desk.sms")} state={sms.state} empty={sms.data?.length === 0 ? t("fd.outbox.empty") : undefined} testId="w-sms">
          <Rows>
            {sms.data?.slice(0, 3).map((m) => (
              <li key={m.id}>
                <bdi dir="ltr">{m.to_number}</bdi>
                {time(m.created_at)}
              </li>
            ))}
          </Rows>
        </Widget>
      </div>
    </div>
  );
}
