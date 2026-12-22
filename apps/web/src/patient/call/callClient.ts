// Browser "phone" client (Phase 7 part 2, ADR 0026). Same-origin WebSocket to clinic-voice
// (/voice/call through the gateway; CSP connect-src 'self'). Sends 16 kHz PCM16 microphone
// frames and keypad digits; plays the 24 kHz PCM16 audio it receives, which is only ever
// approved template audio that passed the outbound gate on the server. A `stop` control flushes
// playback at once (barge-in / emergency interrupt) and reports how long the flush took.
import workletUrl from "./capture-worklet.js?url";

export const PLAYBACK_RATE = 24000;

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
  constructor(private ev: CallEvents) {}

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
      if (ws.readyState === WebSocket.OPEN) ws.send(m.data);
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
    const msg = JSON.parse(data) as { type: string; state?: string };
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
