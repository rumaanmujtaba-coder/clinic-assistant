import { defineConfig, devices } from "@playwright/test";

// Accessibility + runtime-isolation checks on the PRODUCTION build (vite preview serves dist/
// with the same CSP as the nginx gateway). Uses the locally cached Chromium; never downloads.
// E2E_OUT_DIR=dist-preview checks another build: dist/ is what the gateway serves live.
const OUT = process.env.E2E_OUT_DIR ?? "dist";

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  workers: 4,
  reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:4173", ...devices["Desktop Chrome"] },
  webServer: {
    command: `npx vite preview --outDir ${OUT}`,
    url: "http://127.0.0.1:4173/login",
    reuseExistingServer: false,
    timeout: 30_000,
  },
});
