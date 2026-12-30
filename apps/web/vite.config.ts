/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// ADR 0019. Everything the app needs is bundled at build time: no CDN, no remote fonts.
// Assets are always emitted as files (never inlined as data: URIs) so the strict CSP
// (default-src 'self', no data:) in deploy/gateway/nginx.conf also covers fonts.
// The same CSP is set on `vite preview`, so the Playwright checks run under it.
export const CSP =
  "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; " +
  "connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'";

export default defineConfig({
  plugins: [react()],
  build: {
    assetsInlineLimit: 0,
    modulePreload: { polyfill: false },
    sourcemap: false,
  },
  server: {
    // Dev only: /api goes to the gateway's backend port (127.0.0.1), prefix stripped like nginx.
    proxy: {
      "/api": {
        target: "http://127.0.0.1:28080",
        rewrite: (p) => p.replace(/^\/api/, ""),
      },
      // Browser calls (/call) in dev and preview: through the running gateway to clinic-voice.
      "/voice": { target: "http://127.0.0.1:28000", ws: true },
    },
  },
  preview: { host: "127.0.0.1", port: 4173, strictPort: true, headers: { "Content-Security-Policy": CSP } },
  test: {
    environment: "jsdom",
    include: ["tests/**/*.test.{ts,tsx}"],
    setupFiles: ["tests/setup.ts"],
    css: false,
  },
});
