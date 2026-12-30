import type { ReactNode } from "react";
import { textLang } from "../format";
import { useI18n } from "../i18n/I18nProvider";

export type ChatAuthor = "patient" | "assistant" | "staff";

// dir="auto" per message (ui-guidelines §4): an English message inside the Urdu UI keeps LTR.
export function ChatBubble({ author, text, time, staffName }: { author: ChatAuthor; text: string; time: string; staffName?: string }) {
  const { t } = useI18n();
  const who = author === "patient" ? t("chat.you") : author === "assistant" ? t("chat.assistant") : t("chat.staff", { name: staffName ?? "" });
  return (
    <div className={`bubble bubble--${author}`}>
      <span className="bubble__meta">
        {who} · <time><bdi>{time}</bdi></time>
      </span>
      <p className="bubble__text" dir="auto" lang={textLang(text)}>
        {text}
      </p>
    </div>
  );
}

export function ChatLog({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="chat-log" role="log" aria-live="polite" aria-label={label}>
      {children}
    </div>
  );
}
