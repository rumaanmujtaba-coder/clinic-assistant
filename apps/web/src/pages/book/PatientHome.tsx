import { useCallback } from "react";
import { Link } from "react-router";
import { getSlots, getSpecialties, listAppointments, listMyMessages, listWaitlist } from "../../api/patient";
import type { Slot } from "../../api/types";
import { Icon, SpecialtyIcon, type IconName } from "../../components/Icon";
import { useLoad } from "../../components/useLoad";
import { fmtDateTime, fmtTime, isolate, todayLocal } from "../../format";
import { useI18n } from "../../i18n/I18nProvider";
import { isSessionEnded } from "../../patient/errors";
import { OfferCountdown } from "../../patient/OfferCountdown";
import { usePatientSession } from "../../patient/PatientSession";
import { useSpecialtyLabel } from "../../patient/SlotFinder";

export interface FinderStart { specialty: string; provider: string }

/** Each doctor's first free time (the server's list is in time order). */
export function firstFree(slots: Slot[]): Slot[] {
  const seen = new Map<string, Slot>();
  for (const s of [...slots].sort((a, b) => a.starts_at.localeCompare(b.starts_at))) if (!seen.has(s.provider_id)) seen.set(s.provider_id, s);
  return [...seen.values()];
}

function Tile({ to, icon, name, sub }: { to: string; icon: IconName; name: string; sub: string }) {
  return (
    <li>
      <Link className="tile" to={to}>
        <span className="tile__icon"><Icon name={icon} size={24} /></span>
        <span>
          <span className="tile__name">{name}</span>{" "}
          <span className="tile__sub">{sub}</span>
        </span>
      </Link>
    </li>
  );
}

// The patient's home, at the top of /book: only what the booking pages already load. Visit summaries
// are not read here: the server records each reading as "shown to the patient", so that happens only
// on the page that really shows them. There is no read / unread state, so messages show a plain count.
export function PatientHome({ start, onStart, refreshKey }: { start: FinderStart; onStart: (s: FinderStart) => void; refreshKey: number }) {
  const { t, lang } = useI18n();
  const label = useSpecialtyLabel();
  const { token, clear } = usePatientSession();
  const own = useCallback(
    async <T,>(get: (tok: string) => Promise<T>): Promise<T> => {
      try {
        return await get(token!);
      } catch (err) {
        if (isSessionEnded(err)) clear();
        throw err;
      }
    },
    [token, clear],
  );
  const getAppts = useCallback(() => own(listAppointments), [own, refreshKey]); // eslint-disable-line react-hooks/exhaustive-deps
  const getWait = useCallback(() => own(listWaitlist), [own]);
  const getMsgs = useCallback(() => own(listMyMessages), [own]);
  const appts = useLoad(token ? getAppts : null);
  const wait = useLoad(token ? getWait : null, 60_000);
  const msgs = useLoad(token ? getMsgs : null);
  const specialties = useLoad(getSpecialties);
  const free = useLoad(useCallback(() => getSlots({ date: todayLocal() }), [refreshKey])); // eslint-disable-line react-hooks/exhaustive-deps

  const now = Date.now();
  const next = (appts.data ?? []).filter((a) => a.status === "booked" && new Date(a.starts_at).getTime() > now).sort((a, b) => a.starts_at.localeCompare(b.starts_at))[0];
  const offer = token ? (wait.data ?? []).find((w) => w.status === "offered" && w.offer)?.offer : undefined;
  const doctors = firstFree(free.data ?? []).slice(0, 4);
  const nMsgs = token && msgs.data ? msgs.data.length : 0;

  return (
    <div className="bento bento--patient" data-testid="patient-home">
      <section className="next-card" aria-labelledby="home-next-h">
        <span className="tile__icon"><Icon name="appointments" size={24} /></span>
        <div className="grow">
          <h2 id="home-next-h">{t("home.next")}</h2>
          {!token ? (
            <p>{t("home.next.verify")}</p>
          ) : appts.state === "loading" ? (
            <p className="muted" role="status">{t("common.loading")}</p>
          ) : appts.state === "error" ? (
            <p>{t("home.failed")}</p>
          ) : next ? (
            <>
              <p className="next-card__when"><bdi>{fmtDateTime(next.starts_at, lang)}</bdi></p>
              <p dir="auto">{next.provider_name}</p>
            </>
          ) : (
            <p>{t("home.next.none")}</p>
          )}
        </div>
        <Link className="btn btn--secondary btn--patient" to="/book/appointments">{t(!token ? "home.next.open" : next ? "home.next.change" : "home.next.all")}</Link>
      </section>

      {offer && (
        <section className="card card--live offer-card" aria-labelledby="home-offer-h" data-testid="home-offer">
          <div className="grow">
            <h2 id="home-offer-h">{t("home.offer")}</h2>
            <p>
              <bdi>{fmtDateTime(offer.starts_at, lang)}</bdi> · <span dir="auto">{offer.provider_name}</span>
            </p>
            <OfferCountdown expiresAt={offer.expires_at} />
          </div>
          <Link className="btn btn--primary btn--patient" to="/book/waitlist">{t("home.offer.open")}</Link>
        </section>
      )}

      <ul className="launcher" aria-label={t("home.shortcuts")}>
        <Tile to="/book/chat" icon="chat" name={t("nav.book.chat")} sub={t("home.tile.chat")} />
        <Tile to="/call" icon="phone" name={t("nav.book.call")} sub={t("home.tile.call")} />
        <Tile to="/book/waitlist" icon="hourglass" name={t("nav.book.waitlist")} sub={t("home.tile.waitlist")} />
        <Tile
          to="/book/appointments#messages"
          icon="mail"
          name={nMsgs > 0 ? t("home.messages.count", { n: nMsgs }) : t("home.messages")}
          sub={t("home.tile.messages")}
        />
      </ul>

      <section className="widget" aria-labelledby="home-spec-h">
        <h2 id="home-spec-h">{t("home.specialties")}</h2>
        {specialties.state === "loading" ? (
          <div className="skeleton skeleton--rows" aria-hidden="true"><span /><span /></div>
        ) : specialties.state === "error" ? (
          <p className="muted">{t("home.failed")}</p>
        ) : (
          <ul className="chips">
            {specialties.data!.map((s) => (
              <li key={s}>
                <button type="button" className="chip" aria-pressed={start.specialty === s} onClick={() => onStart({ specialty: s, provider: "" })}>
                  <SpecialtyIcon code={s} />
                  {label(s)}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="widget" aria-labelledby="home-free-h">
        <h2 id="home-free-h">{t("home.free")}</h2>
        {free.state === "loading" ? (
          <div className="skeleton skeleton--rows" aria-hidden="true"><span /><span /></div>
        ) : free.state === "error" ? (
          <p className="muted">{t("home.failed")}</p>
        ) : doctors.length === 0 ? (
          <p className="muted">{t("home.free.none")}</p>
        ) : (
          <ul className="doctor-list">
            {doctors.map((d) => (
              <li key={d.provider_id}>
                <button type="button" className="doctor" aria-pressed={start.provider === d.provider_id} onClick={() => onStart({ specialty: d.specialty, provider: d.provider_id })}>
                  <span className="tile__icon tile__icon--sm"><SpecialtyIcon code={d.specialty} /></span>
                  <span className="grow">
                    <strong dir="auto">{d.provider_name}</strong>
                    <span className="muted">{label(d.specialty)}</span>
                  </span>
                  <span className="doctor__time">{t("home.free.from", { time: isolate(fmtTime(d.starts_at, lang)) })}</span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
