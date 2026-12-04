import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../src/i18n/I18nProvider";
import { ThemeProvider, loadThemePref, themeKey } from "../src/theme/ThemeProvider";
import { ThemeToggle } from "../src/components/Toggles";
import { mockBackend, renderApp, signInAs, USERS } from "./helpers";

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function renderToggle(userId: string | null) {
  return render(
    <I18nProvider>
      <ThemeProvider userId={userId}>
        <ThemeToggle />
      </ThemeProvider>
    </I18nProvider>,
  );
}

const html = () => document.documentElement;

describe("theme toggle", () => {
  it("defaults to the system preference (no data-theme attribute)", () => {
    renderToggle("u1");
    expect(html().hasAttribute("data-theme")).toBe(false);
    expect(screen.getByRole("button", { name: "System" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("dark / light set data-theme on <html>; system removes it", async () => {
    renderToggle("u1");
    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Dark" }));
    expect(html().getAttribute("data-theme")).toBe("dark");
    await user.click(screen.getByRole("button", { name: "Light" }));
    expect(html().getAttribute("data-theme")).toBe("light");
    await user.click(screen.getByRole("button", { name: "System" }));
    expect(html().hasAttribute("data-theme")).toBe(false);
  });

  it("is remembered per user", async () => {
    const { unmount } = renderToggle("user-a");
    await userEvent.setup().click(screen.getByRole("button", { name: "Dark" }));
    unmount();
    expect(loadThemePref("user-a")).toBe("dark");
    expect(loadThemePref("user-b")).toBe("system");
    expect(window.localStorage.getItem(themeKey("user-a"))).toBe("dark");

    html().removeAttribute("data-theme");
    renderToggle("user-a");
    expect(html().getAttribute("data-theme")).toBe("dark");
  });

  it("switches to the next user's own preference on sign-in (same browser)", async () => {
    window.localStorage.setItem(themeKey("user-a"), "dark");
    window.localStorage.setItem(themeKey("user-b"), "light");
    const { rerender } = renderToggle("user-a");
    expect(html().getAttribute("data-theme")).toBe("dark");
    rerender(
      <I18nProvider>
        <ThemeProvider userId="user-b">
          <ThemeToggle />
        </ThemeProvider>
      </I18nProvider>,
    );
    await waitFor(() => expect(html().getAttribute("data-theme")).toBe("light"));
  });

  it("keeps working when localStorage throws (private mode / quota)", async () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("denied");
    });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("denied");
    });
    renderToggle("u1");
    await userEvent.setup().click(screen.getByRole("button", { name: "Dark" }));
    expect(html().getAttribute("data-theme")).toBe("dark");
  });

  it("the signed-in app loads the user's stored theme", async () => {
    mockBackend();
    window.localStorage.setItem(themeKey(USERS.admin.id), "dark");
    signInAs("admin");
    renderApp("/staff/admin/health");
    await waitFor(() => expect(html().getAttribute("data-theme")).toBe("dark"));
  });
});
