import { useCallback, useEffect, useState, type FormEvent } from "react";
import { getOutbox, simulateInbound } from "../../api/frontdesk";
import type { InboundOutcome, OutboxItem } from "../../api/types";
import { addDays, fmtDateTime, fmtDay, isolate, textLang, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { Select, TextArea, TextInput } from "../../components/Field";
import { CodeTip } from "../../components/Reasons";
import { RecordList } from "../../components/RecordList";
import { Facts, SlideOver } from "../../components/SlideOver";
import { StatRow } from "../../components/StatRow";
import { Group, groupBy, useList } from "../../components/useList";
import { When } from "../../components/When";
import { templateName } from "../../templates";
import { ErrorText, staffErrorKey, useStaffToken } from "./shared";

const OUTCOME_KEY: Record<InboundOutcome, MessageKey> = {
  accepted: "fd.inbound.outcome.accepted",
  to_front_desk: "fd.inbound.outcome.to_front_desk",
  no_live_offer: "fd.inbound.outcome.no_live_offer",
};

// Mock SMS outbox (ADR 0008): what the SMS adapter would have sent. Nothing leaves the machine.
// rendered_text is the gated render of an approved template, shown with dir="auto".
export function OutboxPage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<OutboxItem[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [from, setFrom] = useState("");
  const [body, setBody] = useState("");
  const [formErr, setFormErr] = useState<{ from?: string; body?: string }>({});
  const [outcome, setOutcome] = useState<InboundOutcome | null>(null);
  const [sentN, setSentN] = useState(0); // a new key shows the toast again
  const [sending, setSending] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      setItems(await getOutbox(token));
      setError(null);
    } catch (err) {
      setItems([]);
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  async function simulate(e: FormEvent) {
    e.preventDefault();
    const errs: typeof formErr = {};
    if (!from.trim()) errs.from = t("fd.inbound.error.from");
    if (!body.trim()) errs.body = t("fd.inbound.error.body");
    setFormErr(errs);
    if (errs.from || errs.body) return;
    setSending(true);
    setOutcome(null);
    setError(null);
    try {
      const r = await simulateInbound(token, from.trim(), body.trim());
      setOutcome(r.outcome);
      setSentN((n) => n + 1);
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setSending(false);
    }
  }

  const open = items?.find((i) => i.id === openId) ?? null;
  const language = (l: string) => t(l === "ur" ? "fd.cb.lang.ur" : "fd.cb.lang.en");
  const isToday = (i: OutboxItem) => todayLocal(new Date(i.created_at)) === todayLocal();
  const all = [...(items ?? [])].sort((a, b) => b.created_at.localeCompare(a.created_at));
  const recent = [...new Set(all.map((i) => i.to_number))].slice(0, 10);
  // The three most used kinds of message.
  const top = groupBy(all, (i) => i.template_key).map(([k, l]) => [k, l.length] as const).sort((a, b) => b[1] - a[1]).slice(0, 3);
  const { shown, toolbar, nothing, pick } = useList(items, {
    quick: { today: isToday, ...Object.fromEntries(top.map(([k]) => [k, (i: OutboxItem) => i.template_key === k])) },
    text: (i) => `${i.to_number} ${templateName(i.template_key, t)} ${i.rendered_text}`,
    searchLabel: t("fd.outbox.search"),
    filters: [
      { key: "type", label: t("fd.outbox.type"), get: (i) => i.template_key, name: (v) => templateName(v, t) },
      { key: "language", label: t("fd.cb.language"), get: (i) => textLang(i.rendered_text), name: language },
    ],
    sorts: [
      { key: "newest", label: t("sort.newest"), cmp: (a, b) => b.created_at.localeCompare(a.created_at) },
      { key: "oldest", label: t("sort.oldest"), cmp: (a, b) => a.created_at.localeCompare(b.created_at) },
    ],
  });

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.frontdesk.outbox.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={busy} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.frontdesk.outbox.body")}</p>
      <ErrorText k={error} />
      <section className="card stack sim" aria-labelledby="fd-inbound-h" data-testid="sms-sim">
        <div className="sim__head">
          <span className="widget__icon"><Icon name="sms" /></span>
          <h2 id="fd-inbound-h">{t("fd.inbound.title")}</h2>
        </div>
        <p className="muted">{t("fd.inbound.intro")}</p>
        <form className="stack" onSubmit={simulate} noValidate>
          <div className="sim__fields">
            {recent.length > 0 && (
              <Select
                label={t("fd.inbound.recent")}
                value={recent.includes(from) ? from : ""}
                onChange={(e) => setFrom(e.target.value)}
                options={[{ value: "", label: t("fd.inbound.recent.choose") }, ...recent.map((n) => ({ value: n, label: isolate(n) }))]}
              />
            )}
            <TextInput label={t("fd.inbound.from")} kind="phone" value={from} onChange={(e) => setFrom(e.target.value)} error={formErr.from} dir="ltr" />
            <TextArea label={t("fd.inbound.body")} value={body} onChange={(e) => setBody(e.target.value)} error={formErr.body} rows={2} maxLength={1000} />
          </div>
          <div className="row sim__send">
            {/* They only fill the message in; nothing goes until "Send". */}
            <div className="row" role="group" aria-label={t("fd.inbound.quick")}>
              {(["1", "2"] as const).map((k) => (
                <button key={k} type="button" className="chip" aria-pressed={body.trim() === k} onClick={() => setBody(k)}>
                  {t(k === "1" ? "fd.inbound.quick.1" : "fd.inbound.quick.2")}
                </button>
              ))}
            </div>
            <Button type="submit" icon={<Icon name="send" mirror />} loading={sending}>
              {t("fd.inbound.submit")}
            </Button>
          </div>
          {outcome && (
            <div data-testid="inbound-outcome" className="sim__result" key={sentN}>
              <AlertBanner kind={outcome === "accepted" ? "success" : "info"} title={t("fd.inbound.outcome")}>
                {t(OUTCOME_KEY[outcome] ?? "fd.inbound.outcome.to_front_desk")}
              </AlertBanner>
              <p className="toast" aria-hidden="true">{t(OUTCOME_KEY[outcome] ?? "fd.inbound.outcome.to_front_desk")}</p>
            </div>
          )}
        </form>
      </section>
      {items && !(error && items.length === 0) && (
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "today", icon: "send", label: t("stats.sentToday"), n: items.filter(isToday).length, ...pick("today") },
            { key: "all", icon: "sms", label: t("stats.allMessages"), n: items.length },
            ...top.map(([type, n]) => ({ key: type, icon: "mail" as const, label: templateName(type, t), n, ...pick(type) })),
          ]}
        />
      )}
      {toolbar}
      {open && (
        <SlideOver key={open.id} title={templateName(open.template_key, t)} onClose={() => setOpenId(null)} testId="sms-detail">
          <Facts
            rows={[
              [t("fd.col.to"), <bdi dir="ltr" className="nowrap">{open.to_number}</bdi>],
              [t("fd.col.time"), <bdi>{fmtDateTime(open.created_at, lang)}</bdi>],
              [t("fd.cb.language"), language(textLang(open.rendered_text))],
              [t("fd.col.template"), <code dir="ltr">{open.template_key}</code>],
              [t("fd.col.text"), <p className="outbox-text" dir="auto" lang={textLang(open.rendered_text)}>{open.rendered_text}</p>],
            ]}
          />
        </SlideOver>
      )}
      {items === null ? (
        <Loading />
      ) : items.length === 0 ? (
        <p className="empty-state">{t("fd.outbox.empty")}</p>
      ) : shown.length === 0 ? (
        nothing
      ) : (
        groupBy(shown, (i) => todayLocal(new Date(i.created_at))).map(([day, list]) => {
          const name = day === todayLocal() ? t("day.today") : day === addDays(todayLocal(), -1) ? t("day.yesterday") : fmtDay(day, lang);
          return (
            <Group key={day} title={name} n={list.length}>
              <RecordList
                caption={`${t("page.frontdesk.outbox.title")}: ${name}`}
                rows={list}
                rowKey={(i) => i.id}
                onOpen={(i) => setOpenId(i.id)}
                selected={openId}
                columns={[
                  { key: "tpl", line: 1, header: t("fd.col.template"), render: (i) => <CodeTip text={templateName(i.template_key, t)} codes={[i.template_key]} /> },
                  { key: "to", line: 1, header: t("fd.col.to"), render: (i) => <bdi dir="ltr" className="nowrap sms-to">{i.to_number}</bdi> },
                  { key: "text", line: 2, header: t("fd.col.text"), render: (i) => <p className="outbox-text" dir="auto" lang={textLang(i.rendered_text)} data-testid="outbox-text">{i.rendered_text}</p> },
                  { key: "time", line: "end", header: t("fd.col.time"), render: (i) => <When at={i.created_at} /> },
                ]}
              />
            </Group>
          );
        })
      )}
    </div>
  );
}
