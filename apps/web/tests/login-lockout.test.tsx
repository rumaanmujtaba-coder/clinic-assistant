import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json, mockApi } from "./apiMock";
import { renderApp } from "./helpers";

// L-2 (ADR 0039 §5): a locked username (429 from /api/auth/login) gets a clear message.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

describe("login lockout", () => {
  it("429 shows the lockout message and stays on /login", async () => {
    mockApi({ "POST /api/auth/login": () => json({ detail: "locked" }, 429) });
    renderApp("/login");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), "synthetic-user");
    await user.type(screen.getByLabelText("Password"), "synthetic-wrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Too many failed sign-ins");
    expect(screen.getByTestId("location").textContent).toBe("/login");
  });
});
