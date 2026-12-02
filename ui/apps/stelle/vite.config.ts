import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    // `stelle serve` serves the built UI from the Python package.
    outDir: "../../../src/stelle/server/static",
    emptyOutDir: true,
  },
  test: {
    environment: "happy-dom",
  },
});
