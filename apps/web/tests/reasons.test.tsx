import { readFileSync } from "node:fs";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { Reasons } from "../src/components/Reasons";
import { I18nProvider, isMessageKey, translate, type Lang, type MessageKey } from "../src/i18n/I18nProvider";
import ur from "../src/i18n/ur.json";
import { mergeReasons, reasonText } from "../src/reasons";

const T = (lang: Lang) => (k: MessageKey, v?: Record<string, string | number>) => translate(lang, k, v);
const en = T("en");

describe("red-flag reasons in plain words", () => {
  it("every category of the red-flag rules has its own wording in English and Urdu", () => {
    const yaml = readFileSync("../../services/safety/redflag/lexicon.yaml", "utf8");
    const ids = [...yaml.matchAll(/^ {2}- id: (\w+)/gm)].map((m) => m[1]);
    expect(ids.length).toBeGreaterThanOrEqual(24);
    for (const id of [...ids, "other_red_flag"]) {
      expect(isMessageKey(`reason.${id}`), id).toBe(true);
      expect(ur[`reason.${id}` as MessageKey], id).toMatch(/[\u0600-\u06FF]/);
    }
  });

  it("X and classifier.X are one reason with both codes; a denied symptom stays apart", () => {
    expect(mergeReasons(["anaphylaxis", "classifier.anaphylaxis", "anaphylaxis.negated"], en)).toEqual([
      { text: "Severe allergic reaction", codes: ["anaphylaxis", "classifier.anaphylaxis"] },
      { text: "Mentioned, but patient says no: Severe allergic reaction", codes: ["anaphylaxis.negated"] },
    ]);
    expect(reasonText("classifier.suicidal_ideation_self_harm", en)).toBe("Suicidal thoughts or self-harm");
    expect(reasonText("health.suicidality", en)).toBe("Suicidal thoughts or self-harm");
    expect(reasonText("classifier.timeout", en)).toBe("AI safety check did not finish");
    expect(reasonText("raised_to_floor.urgent", en)).toBe("Raised to Urgent because of an open escalation");
  });

  it("an unknown code is still shown, never blank", () => {
    for (const lang of ["en", "ur"] as const) {
      for (const c of ["brand.new_code", "brand_new.negated", "classifier.", "x"]) expect(reasonText(c, T(lang)).trim()).not.toBe("");
      expect(reasonText("brand.new_code", T(lang))).toContain("brand new code");
    }
  });

  it("the raw code is a tooltip on keyboard focus; Escape hides it, never the reason", async () => {
    render(<I18nProvider lang="en"><Reasons codes={["head_injury"]} also={["classifier.head_injury", "infant_fever.negated"]} /></I18nProvider>);
    const user = userEvent.setup();
    expect(screen.queryByRole("tooltip")).toBeNull();
    await user.tab();
    expect(screen.getByRole("tooltip").textContent).toBe("head_injury, classifier.head_injury");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(screen.getByText("Head injury")).toBeTruthy();
    expect(document.body.textContent).toContain("needs review: Mentioned, but patient says no: Fever in a young baby");
  });

  it("Urdu says معاون for the assistant everywhere", () => {
    expect(JSON.stringify(ur)).not.toContain("اسسٹنٹ");
  });
});
