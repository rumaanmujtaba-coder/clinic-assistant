import { readFileSync } from "node:fs";
import { join } from "node:path";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Table } from "../src/components/Table";
import { textLang } from "../src/format";
import { I18nProvider } from "../src/i18n/I18nProvider";
import { OfferCountdown, minutesLeft } from "../src/patient/OfferCountdown";
import { PUBLIC_ROUTES, mockApi } from "./apiMock";
import { renderApp } from "./helpers";

// UI refresh, stage 2. Synthetic data only.
beforeEach(() => window.sessionStorage.clear());
afterEach(() => vi.unstubAllGlobals());

const msg = (id: number, role: string, text: string, template_key: string | null) => ({ id, role, text, template_key, created_at: "2031-01-01T09:00:00Z", author: null });

describe("patient chat", () => {
  it("says the assistant is replying while a message is on its way; emergency advice is a red alert with the server's exact text", async () => {
    const welcome = msg(1, "assistant", "Hello (synthetic).", "chat.welcome");
    let answer!: () => void;
    const gate = new Promise<void>((r) => { answer = r; });
    mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "tok", id: "c1", mode: "ai", verified: false, language: "en", messages: [welcome] },
    });
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", async (input: RequestInfo | URL, init?: RequestInit) => {
      if (!String(input).endsWith("/conversations/current/messages")) return base(input, init);
      await gate;
      const out = [welcome, msg(2, "patient", "Synthetic text", null), msg(3, "assistant", "Synthetic approved advice.", "safety.emergency_advice")];
      return Response.json({ id: "c1", mode: "ai", verified: false, language: "en", messages: out, new_messages: out.slice(1), action: "escalated", ui: null });
    });
    renderApp("/book/chat");
    await screen.findByText("Hello (synthetic).");
    expect(screen.queryByTestId("chat-replying")).toBeNull();
    await userEvent.type(screen.getByLabelText("Your message"), "Synthetic text{Enter}");
    expect((await screen.findByTestId("chat-replying")).textContent).toContain("The assistant is replying");
    answer();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("⚠");
    expect(alert.textContent).toContain("Emergency");
    expect(within(alert).getByText("Synthetic approved advice.")).toBeTruthy();
    expect(alert.querySelector("button")).toBeNull();
    await waitFor(() => expect(screen.queryByTestId("chat-replying")).toBeNull());
  });
});

describe("waitlist offer countdown", () => {
  const show = (ms: number) =>
    render(<I18nProvider><OfferCountdown expiresAt={new Date(Date.now() + ms).toISOString()} /></I18nProvider>).getByTestId("offer-countdown").textContent;

  it("rounds down and never says there is time when there is not", () => {
    expect(minutesLeft("2031-01-01T10:00:59Z", Date.parse("2031-01-01T10:00:00Z"))).toBe(0);
    expect(show(125 * 60_000 + 5_000)).toContain("2 h 5 min left");
    document.body.innerHTML = "";
    expect(show(30_000)).toContain("Less than a minute");
    document.body.innerHTML = "";
    expect(show(-1_000)).toContain("may have ended");
  });
});

describe("shared", () => {
  it("a table stays a table for screen readers in the card layout, and each cell carries its column name", () => {
    render(<I18nProvider><Table caption="Synthetic" rows={[{ id: "1" }]} rowKey={(r) => r.id} columns={["a", "b", "c", "d", "e", "f"].map((k) => ({ key: k, header: `Col ${k}`, render: () => k }))} /></I18nProvider>);
    const table = document.querySelector("table")!;
    expect(table.getAttribute("role")).toBe("table");
    expect(table.getAttribute("data-size")).toBe("l");
    for (const td of table.querySelectorAll("td")) {
      expect(td.getAttribute("role")).toBe("cell");
      expect(td.getAttribute("data-label")).toMatch(/^Col /);
    }
  });

  it("free text gets the font of its script", () => {
    expect(textLang("جی ہاں")).toBe("ur");
    expect(textLang("ji haan")).toBe("en");
  });

  it("stylesheets use logical properties and token colours only", () => {
    for (const f of ["components/components.css", "components/app.css", "pages/pages.css", "pages/patient/call.css", "patient/call/heard.css", "patient/call/voiceorb.css", "theme/base.css"]) {
      const css = readFileSync(join(__dirname, "..", "src", f), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
      expect(css, f).not.toMatch(/#[0-9a-f]{3,8}\b/i);
      expect(css, f).not.toMatch(/(margin|padding|border)-(left|right)|[\s;{](left|right):/);
    }
  });
});
