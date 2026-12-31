import { useEffect, useState } from "react";
import { listChats } from "../api/chat";
import { getCallbacks, getQueue } from "../api/frontdesk";
import type { ChatSummary, QueueItem } from "../api/types";
import { groupEscalations, isRedFlag } from "../pages/frontdesk/escalationGroups";

/** Open red flags, one per conversation (as on the Live queue, L-2 / L-3). */
export const redFlagGroups = (items: QueueItem[]) =>
  groupEscalations(
    items
      .filter((i) => i.kind === "escalation")
      .map((i) => ({ id: i.id, severity: i.urgency, reason_codes: i.reason_codes, patient: i.patient_name, raised_at: i.created_at, conversation_id: i.conversation_id ?? null })),
  ).filter((g) => isRedFlag(g.severity));

/** For the home page: those still waiting for an action first, then the newest. `pendingIds` are the
 * escalations of the conversation that have no recorded action yet. */
export function homeRedFlags(items: QueueItem[]) {
  const pending = new Map(redFlagGroups(items.filter((i) => i.acknowledged === false)).map((g) => [g.key, g.ids]));
  return redFlagGroups(items)
    .map((g) => ({ ...g, pendingIds: pending.get(g.key) ?? [] }))
    .sort((a, b) => Number(b.pendingIds.length > 0) - Number(a.pendingIds.length > 0) || b.latestAt.localeCompare(a.latestAt));
}

export const chatsNeedingStaff = (chats: ChatSummary[]) => chats.filter((c) => !c.ended && (c.needs_staff || c.waiting_staff || c.escalated));

// Counts beside the front desk's menu links, from the lists those pages already show. A list that
// cannot be read shows NO count (never a reassuring 0); its page says what is wrong.
export function useDeskCounts(enabled: boolean, token: string | null) {
  const [n, setN] = useState({ redFlags: 0, chats: 0, callbacks: 0 });
  useEffect(() => {
    if (!enabled || !token) return;
    let live = true;
    const put = (k: keyof typeof n) => (v: number) => live && setN((o) => (o[k] === v ? o : { ...o, [k]: v }));
    const load = () => {
      getQueue(token).then((q) => put("redFlags")(redFlagGroups(q).length), () => put("redFlags")(0));
      listChats(token).then((c) => put("chats")(chatsNeedingStaff(c).length), () => put("chats")(0));
      getCallbacks(token).then((c) => put("callbacks")(c.length), () => put("callbacks")(0));
    };
    load();
    const h = window.setInterval(load, 30_000);
    return () => {
      live = false;
      window.clearInterval(h);
    };
  }, [enabled, token]);
  return n;
}
