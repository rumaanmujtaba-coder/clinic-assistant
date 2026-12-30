import type { CallStatus } from "./callClient";
import "./voiceorb.css";

/** What the orb shows. It pictures the call STATE, not the sound level. */
export type OrbState = "idle" | "connecting" | "listening" | "speaking" | "waiting" | "off";
export const ORB_STATES: readonly OrbState[] = ["idle", "connecting", "listening", "speaking", "waiting", "off"];

export function orbState(status: CallStatus, speaking: boolean): OrbState {
  switch (status) {
    case "idle":
    case "connecting":
      return status;
    case "ended":
    case "unavailable":
    case "busy":
    case "mic_denied":
      return "off";
    case "transferred":
    case "declined":
      return speaking ? "speaking" : "waiting";
    default:
      return speaking ? "speaking" : "listening";
  }
}

const HANDSET = "M7 4h3l1.5 4-2 1.5a10 10 0 0 0 5 5l1.5-2 4 1.5v3a2 2 0 0 1-2.2 2A15.8 15.8 0 0 1 5 6.2 2 2 0 0 1 7 4z";
// A different picture per state, so the state never depends on colour or motion alone.
const GLYPH: Record<Exclude<OrbState, "speaking">, string> = {
  idle: HANDSET,
  connecting: HANDSET,
  listening: "M12 3a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3zM6 11a6 6 0 0 0 12 0M12 17v4M9 21h6",
  waiting: "M12 3a9 9 0 1 1 0 18 9 9 0 0 1 0-18zM12 7.5V12l3 2",
  off: "M3.5 14.5c5-4.7 12-4.7 17 0l-2 2.7-3.5-1.4v-2.3a11 11 0 0 0-6 0v2.3l-3.5 1.4z",
};

// Decorative (aria-hidden): the same state is always written next to it in a live region.
// `quiet` stills and shrinks it while an emergency notice is on the page.
export function VoiceOrb({ state, quiet = false }: { state: OrbState; quiet?: boolean }) {
  return (
    <div className="orb" data-state={state} data-quiet={quiet || undefined} data-testid="voice-orb" aria-hidden="true">
      <span className="orb__ring orb__ring--outer" />
      <span className="orb__ring orb__ring--inner" />
      <span className="orb__core">
        {state === "speaking" ? (
          <span className="orb__wave">
            <i /><i /><i /><i /><i />
          </span>
        ) : (
          <svg className="orb__glyph" viewBox="0 0 24 24" focusable="false">
            <path d={GLYPH[state]} />
          </svg>
        )}
      </span>
    </div>
  );
}
