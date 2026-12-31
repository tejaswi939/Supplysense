import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Same origin for page and API, so the session cookie works and no CORS is needed.
  server: { port: 5173, strictPort: true, proxy: { "/api": process.env.API_URL ?? "http://127.0.0.1:8000" } },
  test: { include: ["src/**/*.test.tsx"], environment: "jsdom", setupFiles: "./src/test/setup.ts", restoreMocks: true, unstubGlobals: true },
});
