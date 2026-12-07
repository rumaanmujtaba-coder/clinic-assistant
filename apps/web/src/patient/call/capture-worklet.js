// Microphone capture for the browser phone (ADR 0026). Runs in the AudioWorklet scope: averages
// the context-rate float samples down to 16 kHz mono PCM16 and posts 512-sample frames (32 ms,
// the Silero VAD frame) to the page, which sends them to clinic-voice. Loaded from 'self' (CSP).
class CaptureProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.acc = 0;
    this.n = 0;
    this.pos = 0;
    this.frame = new Int16Array(512);
    this.i = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let k = 0; k < ch.length; k++) {
      this.acc += ch[k];
      this.n += 1;
      this.pos += 1;
      if (this.pos >= this.ratio) {
        this.pos -= this.ratio;
        const v = Math.max(-1, Math.min(1, this.acc / this.n));
        this.acc = 0;
        this.n = 0;
        this.frame[this.i++] = v < 0 ? v * 0x8000 : v * 0x7fff;
        if (this.i === this.frame.length) {
          this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
          this.frame = new Int16Array(512);
          this.i = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("clinic-capture", CaptureProcessor);
