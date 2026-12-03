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
    // `pnpm dev` talks to a running `stelle serve` on port 7240. Sign in on that server
    // first: browsers share cookies across ports on the same host, so serve on 127.0.0.1.
    host: "127.0.0.1",
    proxy: {
      "/api": {
        target: "http://127.0.0.1:7240",
        changeOrigin: true,
        configure: (proxy) => {
          // The server refuses other origins. The dev server is a different port.
          proxy.on("proxyReq", (req) => req.removeHeader("origin"));
        },
      },
    },
  },
  test: {
    environment: "happy-dom",
    setupFiles: ["./vitest.setup.ts"],
    exclude: ["e2e/**", "demo/**", "node_modules/**"],
  },
});
