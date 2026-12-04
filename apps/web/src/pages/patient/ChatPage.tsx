import { useI18n } from "../../i18n/I18nProvider";
import { ChatLog } from "../../components/ChatBubble";
import { Placeholder } from "../Placeholder";

// Phase 6 part 2 wires this to the turn engine. Replies will be approved templates only.
export function ChatPage() {
  const { t } = useI18n();
  return (
    <Placeholder title="page.patient.chat.title" body="page.patient.chat.body">
      <section className="card" aria-label={t("page.patient.chat.history")}>
        <ChatLog label={t("page.patient.chat.history")}>{null}</ChatLog>
      </section>
    </Placeholder>
  );
}
