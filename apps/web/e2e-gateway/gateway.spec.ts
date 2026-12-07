import { expect, test } from "@playwright/test";

// /login through clinic-gateway renders visible text: the JS and CSS bundles load (right MIME
// types under X-Content-Type-Options: nosniff) and the strict CSP is not violated.
test("login page through the gateway shows visible text", async ({ page, request }) => {
  const up = await request.get("/login", { timeout: 2_000 }).then((r) => r.ok(), () => false);
  test.skip(!up, "clinic-gateway is not serving 127.0.0.1:28000");

  const refused: string[] = [];
  const external: string[] = [];
  page.on("console", (m) => {
    if (/Refused|MIME|Content Security Policy/i.test(m.text())) refused.push(m.text());
  });
  page.on("pageerror", (e) => refused.push(e.message));
  page.on("request", (r) => {
    if (!r.url().startsWith("http://127.0.0.1:28000/")) external.push(r.url());
  });

  await page.goto("/login");
  const heading = page.getByRole("heading", { level: 1 });
  await expect(heading).toBeVisible();
  await expect(heading).toHaveText(/Sign in|سائن ان/);
  expect((await page.locator("body").innerText()).trim().length).toBeGreaterThan(0);
  expect(refused).toEqual([]);
  expect(external).toEqual([]);
});
