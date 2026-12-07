import { defineConfig, devices } from "@playwright/test";

// The REAL delivery path: clinic-gateway (nginx) on 127.0.0.1:28000, not vite preview. Catches
// gateway-only faults such as wrong MIME types (blank page under nosniff). Needs the gateway up:
//   docker compose -f deploy/compose.yaml up -d --no-deps gateway
// Skips when :28000 is not listening. Uses the locally cached Chromium; never downloads.
export default defineConfig({
  testDir: "e2e-gateway",
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: "http://127.0.0.1:28000", ...devices["Desktop Chrome"] },
});
