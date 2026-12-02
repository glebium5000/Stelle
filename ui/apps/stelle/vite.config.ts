import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // `stelle serve` serves the built UI from the Python package.
    outDir: "../../../src/stelle/server/static",
    emptyOutDir: true,
    // One local app, loaded from 127.0.0.1: a single bundle is fine.
    chunkSizeWarningLimit: 2000,
  },
  server: {
    // `pnpm dev` talks to a running `stelle serve`. Sign in on that server first.
    proxy: { "/api": { target: "http://127.0.0.1:7240", changeOrigin: true } },
  },
  test: {
    environment: "happy-dom",
    setupFiles: ["./vitest.setup.ts"],
    exclude: ["e2e/**", "node_modules/**"],
  },
});
