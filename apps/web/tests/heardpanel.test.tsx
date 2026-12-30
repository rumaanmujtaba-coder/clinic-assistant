import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import en from "../src/i18n/en.json";
import { meantKey, turnUse } from "../src/patient/call/HeardPanel";

const repo = (p: string) => readFileSync(join(__dirname, "..", "..", "..", p), "utf8");

describe("what the assistant heard", () => {
  it("a turn is 'used' only when the server said what it understood", () => {
    expect(turnUse({ n: 1, text: "x", unclear: ["too_quiet"] })).toBe("ignored");
    expect(turnUse({ n: 1, text: "x", unclear: [] })).toBe("clear");
    expect(turnUse({ n: 1, text: "x", understood: { action: "not_understood", intent: "other" } })).toBe("notUnderstood");
    expect(turnUse({ n: 1, text: "x", understood: { action: "booked" } })).toBe("used");
  });

  it("every reason the server can send has plain words", () => {
    const src = repo("services/voice/audio_config.py");
    const body = src.slice(src.indexOf("def suspect_reasons"), src.indexOf("return tuple(dict.fromkeys(out))"));
    const codes = [...body.matchAll(/out\.append\("(\w+)"\)/g)].map((m) => m[1]);
    const over = repo("services/voice/orchestrator.py");
    codes.push(...[...over.slice(over.indexOf("def unclear_reasons")).split("return reasons")[0].matchAll(/\(\*reasons, "(\w+)"\)/g)].map((m) => m[1]));
    expect(codes.length).toBeGreaterThanOrEqual(12);
    for (const c of codes) expect(Object.keys(en), c).toContain(`call.why.${c}`);
  });

  it("intents and actions read as plain words; an escalation is never shown as an ordinary answer", () => {
    expect(meantKey({ intent: "faq_fees" })).toBe("call.meant.faq_fees");
    expect(meantKey({ action: "slot_chosen" })).toBe("call.meant.answer");
    expect(meantKey({ action: "escalated_urgent", intent: "book_appointment" })).toBe("call.meant.safety");
  });
});
