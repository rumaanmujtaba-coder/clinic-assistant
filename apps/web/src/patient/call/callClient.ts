// Browser "phone" client (Phase 7 part 2, ADR 0026). Same-origin WebSocket to clinic-voice
// (/voice/call through the gateway; CSP connect-src 'self'). Sends 16 kHz PCM16 microphone
// frames and keypad digits; plays the 24 kHz PCM16 audio it receives, which is only ever
// approved template audio that passed the outbound gate on the server. A `stop` control flushes
// playback at once (barge-in / emergency interrupt) and reports how long the flush took.
import workletUrl from "./capture-worklet.js?url";

export const PLAYBACK_RATE = 24000;
/** A typed caller turn (server cap: services.voice.orchestrator.TYPED_MAX_CHARS). */
export const TYPED_MAX = 300;

/** A keyboard key as a keypad key: 0-9, * (U-2: hear the options again), numpad, Urdu /
 * Arabic-Indic digits; else null. */
export function keypadDigit(key: string): string | null {
  if (/^[0-9*]$/.test(key)) return key;
  const urdu = "۰۱۲۳۴۵۶۷۸۹".indexOf(key);
  if (urdu >= 0) return String(urdu);
  const arabic = "٠١٢٣٤٥٦٧٨٩".indexOf(key);
  return arabic >= 0 ? String(arabic) : null;
}

export type CallStatus =
  | "idle"
  | "connecting"
  | "consent"
  | "active"
  | "transferred"
  | "declined"
  | "keypad"
  | "staff"
  | "ended"
  | "unavailable"
  | "busy"
  | "mic_denied";

export interface CallEvents {
  onStatus(s: CallStatus): void;
  onSpeaking(speaking: boolean): void;
  onEmergency(): void;
  onAiUnavailable(): void;
  /** The template now playing (its key, never its text). */
  onTemplate?(key: string): void;
  /** ADR 0041 (test service only): the server will say what it heard. */
  onHeardAvailable?(): void;
  onHeard?(h: Heard): void;
}

/** One recognised turn of this caller ("Show what the assistant heard"; never in production).
 * The words arrive first; what was understood arrives later with the same `n`. */
export interface Heard {
  n: number;
  text?: string;
  unclear?: string[];
  understood?: Record<string, string>;
}

/** PCM16 little-endian bytes -> float samples in [-1, 1]. */
export function pcm16ToFloat(buf: ArrayBuffer): Float32Array {
  const view = new DataView(buf);
  const out = new Float32Array(Math.floor(buf.byteLength / 2));
  for (let i = 0; i < out.length; i++) out[i] = view.getInt16(i * 2, true) / 0x8000;
  return out;
}

export function voiceUrl(loc: Location = window.location): string {
  const proto = loc.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${loc.host}/voice/call`;
}

const STATE_MAP: Record<string, CallStatus> = {
  consent: "consent",
  active: "active",
  transferred: "transferred",
  declined: "declined",
  keypad: "keypad",
  staff: "staff",
  ended: "ended",
};

/** Plays PCM16 chunks back to back; `flush()` stops everything scheduled. */
export class Player {
  private next = 0;
  private sources: AudioBufferSourceNode[] = [];
  constructor(private ctx: AudioContext) {}

  play(buf: ArrayBuffer): void {
    const samples = pcm16ToFloat(buf);
    if (!samples.length) return;
    const ab = this.ctx.createBuffer(1, samples.length, PLAYBACK_RATE);
    ab.getChannelData(0).set(samples);
    const src = this.ctx.createBufferSource();
    src.buffer = ab;
    src.connect(this.ctx.destination);
    const at = Math.max(this.next, this.ctx.currentTime + 0.02);
    src.start(at);
    this.next = at + ab.duration;
    this.sources.push(src);
    src.onended = () => {
      this.sources = this.sources.filter((s) => s !== src);
    };
  }

  get busy(): boolean {
    return this.sources.length > 0;
  }

  flush(): number {
    const t0 = performance.now();
    for (const s of this.sources) {
      try {
        s.stop();
      } catch {
        /* already stopped */
      }
    }
    this.sources = [];
    this.next = 0;
    return performance.now() - t0;
  }
}

export class CallSession {
  private ws: WebSocket | null = null;
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private player: Player | null = null;
  /** Push-to-talk (ADR 0036): off = hands-free (the default). On: microphone frames are sent
   * only while the caller holds; the server drops them outside the hold too. */
  private ptt = false;
  private held = false;
  /** ADR 0040: "Let me interrupt by speaking". Off = only a key stops the assistant. */
  private speechBarge = false;
  constructor(private ev: CallEvents) {}

  /** Whether a captured microphone frame goes to the server now. */
  sendsAudio(): boolean {
    return !this.ptt || this.held;
  }

  async start(): Promise<void> {
    this.ev.onStatus("connecting");
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        // ADR 0030 §4: the browser's echo canceller, noise suppression and gain control.
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
      });
    } catch {
      this.ev.onStatus("mic_denied");
      return;
    }
    this.ctx = new AudioContext();
    this.player = new Player(this.ctx);
    await this.ctx.audioWorklet.addModule(workletUrl);
    const node = new AudioWorkletNode(this.ctx, "clinic-capture");
    this.ctx.createMediaStreamSource(this.stream).connect(node);
    const ws = new WebSocket(voiceUrl());
    ws.binaryType = "arraybuffer";
    this.ws = ws;
    node.port.onmessage = (m: MessageEvent<ArrayBuffer>) => {
      if (ws.readyState === WebSocket.OPEN && this.sendsAudio()) ws.send(m.data);
    };
    ws.onopen = () => {
      // choices made before the call started (messages sent while connecting are dropped)
      if (this.ptt) this.sendJson({ type: "ptt", mode: true });
      if (this.speechBarge) this.sendJson({ type: "barge_mode", speech: true });
    };
    ws.onmessage = (m: MessageEvent) => this.onMessage(m.data);
    ws.onclose = () => {
      this.ev.onSpeaking(false);
      this.cleanup();
    };
    ws.onerror = () => this.ev.onStatus("unavailable");
  }

  onMessage(data: ArrayBuffer | string): void {
    if (typeof data !== "string") {
      this.player?.play(data);
      this.ev.onSpeaking(true);
      return;
    }
    const msg = JSON.parse(data) as { type: string; state?: string; template_key?: string } & Partial<Heard>;
    switch (msg.type) {
      case "state":
        if (msg.state && STATE_MAP[msg.state]) this.ev.onStatus(STATE_MAP[msg.state]);
        break;
      case "stop": {
        const ms = this.player?.flush() ?? 0;
        this.ev.onSpeaking(false);
        this.ws?.send(JSON.stringify({ type: "stopped", ms }));
        break;
      }
      case "speaking":
        if (msg.template_key) this.ev.onTemplate?.(msg.template_key);
        break;
      case "heard_available":
        this.ev.onHeardAvailable?.();
        break;
      case "heard":
        if (typeof msg.n === "number") this.ev.onHeard?.({ n: msg.n, text: msg.text, unclear: msg.unclear, understood: msg.understood });
        break;
      case "listening":
        this.ev.onSpeaking(false);
        break;
      case "emergency":
        this.ev.onEmergency();
        break;
      case "ai_unavailable":
      case "asr_unavailable":
        this.ev.onAiUnavailable();
        break;
      case "unavailable":
        this.ev.onStatus("unavailable");
        break;
      case "busy":
        this.ev.onStatus("busy");
        break;
    }
  }

  /** Typed digits for an identity step (DTMF 0 stays "staff"). */
  digits(value: string): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "digits", value }));
  }

  /** The caller chooses the keypad menu (no speech used). */
  keypadMenu(): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "keypad" }));
  }

  /** Push-to-talk on / off (hands-free is the default). */
  setPushToTalk(on: boolean): void {
    this.ptt = on;
    this.held = false;
    this.sendJson({ type: "ptt", mode: on });
  }

  /** ADR 0040: spoken interruption on / off for this call (off is the default). */
  setSpeechBarge(on: boolean): void {
    this.speechBarge = on;
    this.sendJson({ type: "barge_mode", speech: on });
  }

  /** Hold (Space / "Hold to talk"): the server stops the assistant at once (barge-in). The
   * player is not flushed here: the server decides (a protected message is never cut). */
  pttDown(): void {
    if (!this.ptt || this.held) return;
    this.held = true;
    this.sendJson({ type: "ptt", down: true });
  }

  /** Release: the turn ends. */
  pttUp(): void {
    if (!this.held) return;
    this.held = false;
    this.sendJson({ type: "ptt", down: false });
  }

  /** "Type instead" (browser call only): a caller turn through the same pipeline as speech. */
  text(value: string): boolean {
    const v = value.trim().slice(0, TYPED_MAX);
    if (!v || this.ws?.readyState !== WebSocket.OPEN) return false;
    this.sendJson({ type: "text", value: v });
    return true;
  }

  private sendJson(msg: object): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(msg));
  }

  /** U-4: a keyboard key or Space (not a keypad key): stop the assistant speaking. The player
   * is not flushed here: the server decides (a protected message is never cut). */
  interrupt(source: "keyboard" | "space" | "button"): void {
    this.sendJson({ type: "interrupt", source });
  }

  key(digit: string): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "key", digit }));
  }

  hangup(): void {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify({ type: "hangup" }));
    this.ws?.close();
    this.cleanup();
    this.ev.onStatus("ended");
  }

  private cleanup(): void {
    this.player?.flush();
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.ctx?.close().catch(() => undefined);
    this.stream = null;
    this.ctx = null;
    this.player = null;
  }
}
