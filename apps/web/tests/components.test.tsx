import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState, type ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";
import { I18nProvider, type Lang } from "../src/i18n/I18nProvider";
import { RedFlagBanner, type RedFlagAction } from "../src/components/alerts/RedFlagBanner";
import { BADGES, StatusBadge, type BadgeKind } from "../src/components/StatusBadge";
import { ApprovalPanel } from "../src/components/ApprovalPanel";
import en from "../src/i18n/en.json";
import ur from "../src/i18n/ur.json";

const wrap = (ui: ReactNode, lang: Lang = "en") => render(<I18nProvider lang={lang}>{ui}</I18nProvider>);

describe("RedFlagBanner (H17-C1, H17-C2 UI part)", () => {
  it("is role=alert with icon + text: what, which patient, when", () => {
    wrap(<RedFlagBanner title="Possible chest pain" patient="SYN-000014" when="09:10" onAction={() => {}} />);
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("Red flag");
    expect(alert.textContent).toContain("Possible chest pain");
    expect(alert.textContent).toContain("SYN-000014");
    expect(alert.textContent).toContain("09:10");
    expect(alert.querySelector('[aria-hidden="true"]')?.textContent).toBe("⚠");
  });

  it("offers ONLY the three actions: no close/dismiss control", () => {
    wrap(<RedFlagBanner title="x" patient="SYN-000001" when="now" onAction={() => {}} />);
    const names = within(screen.getByRole("alert")).getAllByRole("button").map((b) => b.textContent);
    expect(names).toEqual(["Take over", "Assign to clinician", "Call patient"]);
    expect(within(screen.getByRole("alert")).queryByRole("button", { name: /close|dismiss|×/i })).toBeNull();
  });

  it("does not go away on Escape, clicks elsewhere or time; only after an action", async () => {
    vi.useFakeTimers();
    const actions: RedFlagAction[] = [];
    function Host() {
      const [open, setOpen] = useState(true);
      return open ? (
        <RedFlagBanner
          title="x"
          patient="SYN-000001"
          when="now"
          onAction={(a) => {
            actions.push(a);
            setOpen(false); // the owner removes it once the (audited) action is recorded
          }}
        />
      ) : null;
    }
    wrap(<Host />);
    fireEvent.keyDown(screen.getByRole("alert"), { key: "Escape" });
    fireEvent.keyDown(document.body, { key: "Escape" });
    fireEvent.click(document.body);
    vi.advanceTimersByTime(60 * 60 * 1000);
    expect(screen.getByRole("alert")).toBeTruthy();
    vi.useRealTimers();
    await userEvent.setup().click(screen.getByRole("button", { name: "Take over" }));
    expect(actions).toEqual(["takeOver"]);
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("uses the emergency button style only inside the banner", () => {
    wrap(<RedFlagBanner title="x" patient="p" when="w" onAction={() => {}} />);
    for (const b of within(screen.getByRole("alert")).getAllByRole("button")) {
      expect(b.className).toMatch(/btn--emergency/);
    }
  });
});

describe("StatusBadge: icon + text, never colour alone (H17-C1)", () => {
  for (const lang of ["en", "ur"] as Lang[]) {
    it(`every badge kind has a visible text label and an icon (${lang})`, () => {
      const msgs = lang === "en" ? en : ur;
      wrap(
        <>
          {(Object.keys(BADGES) as BadgeKind[]).map((k) => (
            <StatusBadge key={k} kind={k} />
          ))}
        </>,
        lang,
      );
      for (const k of Object.keys(BADGES) as BadgeKind[]) {
        const el = document.querySelector(`[data-kind="${k}"]`)!;
        expect(el.querySelector(".badge__icon")?.textContent?.trim(), k).toBeTruthy();
        expect(el.querySelector(".badge__text")?.textContent, k).toBe(msgs[BADGES[k].label]);
      }
    });
  }
});

describe("ApprovalPanel", () => {
  it("approve needs a click AND a confirmation; reject needs a reason", async () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();
    wrap(<ApprovalPanel source={<p>src</p>} draft={<p>draft</p>} onApprove={onApprove} onReject={onReject} />);
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Approve" }));
    expect(onApprove).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Yes, approve", hidden: true }));
    expect(onApprove).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole("button", { name: "Reject" }));
    expect(onReject).not.toHaveBeenCalled();
    expect(screen.getByText(/Enter a reason before rejecting/)).toBeTruthy();
    await user.type(screen.getByLabelText("Reason for rejecting"), "Wrong patient history");
    await user.click(screen.getByRole("button", { name: "Reject" }));
    expect(onReject).toHaveBeenCalledWith("Wrong patient history");
  });

  it("marks the draft as an AI draft", () => {
    wrap(<ApprovalPanel source="s" draft="d" onApprove={() => {}} onReject={() => {}} />);
    expect(document.querySelector('[data-kind="aiDraft"]')?.textContent).toContain("AI draft");
  });
});
