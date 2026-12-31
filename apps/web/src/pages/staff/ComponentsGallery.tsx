import { useState } from "react";
import { I18nProvider, useI18n, type Lang, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { Select, TextArea, TextInput } from "../../components/Field";
import { Card } from "../../components/Card";
import { Table } from "../../components/Table";
import { BADGES, StatusBadge, type BadgeKind } from "../../components/StatusBadge";
import { HEALTH_BADGES, HealthBadge, type HealthKind } from "../../components/HealthBadge";
import { AlertBanner } from "../../components/AlertBanner";
import { RedFlagBanner } from "../../components/alerts/RedFlagBanner";
import { ChatBubble, ChatLog } from "../../components/ChatBubble";
import { ApprovalPanel } from "../../components/ApprovalPanel";
import { AiDisclosureBar } from "../../components/AiDisclosureBar";
import { ORB_STATES, VoiceOrb, type OrbState } from "../../patient/call/VoiceOrb";
import { usePalette } from "../../theme/palette";
import { Icon, SpecialtyIcon } from "../../components/Icon";
import { ApptBadge, WaitBadge } from "../../components/StateBadges";
import { LanguageToggle, PaletteToggle, ThemeToggle } from "../../components/Toggles";

// Staff-only gallery (ADR 0019 §6). Every component, in both themes and both languages, each
// frame scoped with data-theme / lang / dir. Synthetic content only (CLAUDE.md rule 6).
const FRAMES: { theme: "light" | "dark"; lang: Lang }[] = [
  { theme: "light", lang: "en" },
  { theme: "dark", lang: "en" },
  { theme: "light", lang: "ur" },
  { theme: "dark", lang: "ur" },
];

const ORB_LABEL: Record<OrbState, MessageKey> = {
  idle: "call.status.idle", connecting: "call.status.connecting", listening: "call.listening",
  speaking: "call.speaking", waiting: "call.status.transferred", off: "call.status.ended",
};

interface DemoRow { id: string; patient: string; time: string; status: BadgeKind }
const ROWS: DemoRow[] = [
  { id: "r1", patient: "SYN-000014", time: "09:10", status: "redFlag" },
  { id: "r2", patient: "SYN-000027", time: "09:25", status: "aiDraft" },
  { id: "r3", patient: "SYN-000003", time: "10:05", status: "approved" },
];

function Frame({ theme, lang, idx }: { theme: "light" | "dark"; lang: Lang; idx: number }) {
  const { t } = useI18n();
  const palette = usePalette();
  const [selected, setSelected] = useState(false);
  const [lastAction, setLastAction] = useState<string | null>(null);
  const themeName = t(theme === "light" ? "toggle.theme.light" : "toggle.theme.dark");
  const sec = (key: Parameters<typeof t>[0]) => <h3>{t(key)}</h3>;
  return (
    <section className="gallery-frame stack" data-theme={theme} data-palette={palette} lang={lang} dir={lang === "ur" ? "rtl" : "ltr"} aria-labelledby={`frame-${idx}`} data-testid={`frame-${theme}-${lang}`}>
      <h2 id={`frame-${idx}`}>{t("gallery.frame", { theme: themeName, language: t(lang === "en" ? "lang.en" : "lang.ur") })}</h2>

      <div className="gallery-section">
        {sec("gallery.toggles")}
        <div className="row"><LanguageToggle /><ThemeToggle /><PaletteToggle /></div>
      </div>

      <div className="gallery-section">
        {sec("gallery.buttons")}
        <div className="row">
          <Button>{t("demo.primary")}</Button>
          <Button variant="secondary">{t("demo.secondary")}</Button>
          <Button variant="ghost">{t("demo.ghost")}</Button>
          <Button loading>{t("demo.loading")}</Button>
          <Button variant="secondary" disabled>{t("demo.disabled")}</Button>
          <Button patient icon={<Icon name="send" mirror />}>{t("page.patient.chat.send")}</Button>
        </div>
      </div>

      <div className="gallery-section">
        {sec("gallery.inputs")}
        <div className="grid-2">
          <TextInput label={t("demo.text")} hint={t("demo.textHint")} />
          <TextInput label={t("demo.search")} kind="search" />
          <TextInput label={t("demo.phone")} kind="phone" dir="ltr" />
          <TextInput label={t("demo.otp")} kind="otp" error={t("demo.error")} dir="ltr" />
          <TextInput label={t("demo.date")} kind="date" />
          <TextInput label={t("demo.time")} kind="time" />
          <Select label={t("demo.select")} options={[{ value: "gen", label: t("demo.selectOption1") }, { value: "child", label: t("demo.selectOption2") }]} />
          <TextArea label={t("demo.textarea")} rows={2} />
        </div>
      </div>

      <div className="gallery-section">
        {sec("gallery.cards")}
        <div className="grid-2">
          <Card title={t("demo.cardDefault")} headingLevel={4}><p>{t("demo.cardBody")}</p></Card>
          <Card title={t("demo.cardInteractive")} headingLevel={4} variant={selected ? "selected" : "interactive"} onSelect={() => setSelected((s) => !s)}>
            <p>{t("demo.cardBody")}</p>
          </Card>
          <Card title={t("demo.cardSelected")} headingLevel={4} variant="selected"><p>{t("demo.cardBody")}</p></Card>
        </div>
      </div>

      <div className="gallery-section">
        {sec("gallery.table")}
        <Table<DemoRow>
          caption={t("gallery.table")}
          rows={ROWS}
          rowKey={(r) => r.id}
          columns={[
            { key: "patient", header: t("demo.colPatient"), render: (r) => <bdi>{r.patient}</bdi>, sortValue: (r) => r.patient },
            { key: "time", header: t("demo.colTime"), render: (r) => <bdi>{r.time}</bdi>, sortValue: (r) => r.time },
            { key: "status", header: t("demo.colStatus"), render: (r) => <StatusBadge kind={r.status} /> },
          ]}
        />
      </div>

      <div className="gallery-section">
        {sec("gallery.badges")}
        <div className="row">
          {(Object.keys(BADGES) as BadgeKind[]).map((k) => <StatusBadge key={k} kind={k} />)}
        </div>
        <div className="row">
          {(Object.keys(HEALTH_BADGES) as HealthKind[]).map((k) => <HealthBadge key={k} kind={k} />)}
        </div>
      </div>

      <div className="gallery-section">
        {sec("gallery.chips")}
        <ul className="chips">
          {["ophthalmology", "cardiology", "paediatrics"].map((s, i) => (
            <li key={s}><button type="button" className="chip" aria-pressed={i === 0}><SpecialtyIcon code={s} />{t(`specialty.${s}` as MessageKey)}</button></li>
          ))}
        </ul>
        <div className="row"><ApptBadge status="booked" /><ApptBadge status="no_show" /><WaitBadge status="waiting" /><WaitBadge status="offered" /></div>
      </div>

      <div className="gallery-section stack">
        {sec("gallery.alerts")}
        <AlertBanner kind="info">{t("demo.infoBody")}</AlertBanner>
        <AlertBanner kind="warning">{t("demo.warningBody")}</AlertBanner>
        <AlertBanner kind="degraded">{t("alert.degraded.body")}</AlertBanner>
        <AiDisclosureBar />
      </div>

      <div className="gallery-section stack">
        {sec("gallery.redflag")}
        <RedFlagBanner title={t("demo.redflagTitle")} patient="SYN-000014" when="09:10" onAction={(a) => setLastAction(a)} />
        {lastAction && <p className="muted" role="status">{t("gallery.lastAction", { action: lastAction })}</p>}
      </div>

      <div className="gallery-section">
        {sec("gallery.chat")}
        <ChatLog label={t("gallery.chat")}>
          <ChatBubble author="patient" text={t("demo.patientMsg")} time="10:02" />
          <ChatBubble author="assistant" text={t("demo.assistantMsg")} time="10:02" />
          <ChatBubble author="staff" staffName="Front Desk (seed)" text={t("demo.staffMsg")} time="10:04" />
        </ChatLog>
      </div>

      <div className="gallery-section">
        {sec("page.call.title")}
        <div className="row">
          {ORB_STATES.map((s) => <figure key={s}><VoiceOrb state={s} /><figcaption>{t(ORB_LABEL[s])}</figcaption></figure>)}
        </div>
      </div>

      <div className="gallery-section">
        {sec("gallery.approval")}
        <ApprovalPanel source={<p>{t("demo.sourceText")}</p>} draft={<p>{t("demo.draftText")}</p>} citations={[{ id: "c1", n: 1 }]} onApprove={() => setLastAction("approve")} onReject={() => setLastAction("reject")} />
      </div>
    </section>
  );
}

export function ComponentsGallery() {
  const { t } = useI18n();
  return (
    <div className="stack">
      <h1>{t("gallery.title")}</h1>
      <p className="muted">{t("gallery.intro")}</p>
      {FRAMES.map((f, i) => (
        <I18nProvider key={`${f.theme}-${f.lang}`} lang={f.lang}>
          <Frame theme={f.theme} lang={f.lang} idx={i} />
        </I18nProvider>
      ))}
    </div>
  );
}
