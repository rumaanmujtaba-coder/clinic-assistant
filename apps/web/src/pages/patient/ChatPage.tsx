import { useI18n } from "../../i18n/I18nProvider";
import { ChatPanel } from "../../patient/ChatPanel";
import { PatientSessionProvider } from "../../patient/PatientSession";

// Patient AI chat (Phase 6 part 2b, ADR 0023). Replies are approved templates only, sent through
// the outbound gate; anything the assistant cannot do safely goes to a person.
export function ChatPage({ withSession = false }: { withSession?: boolean }) {
  const { t } = useI18n();
  const body = (
    <div className="stack">
      <h1>{t("page.patient.chat.title")}</h1>
      <p className="muted">{t("page.patient.chat.body")}</p>
      <ChatPanel />
    </div>
  );
  return withSession ? <PatientSessionProvider>{body}</PatientSessionProvider> : body;
}
