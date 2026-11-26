import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// In the cluster the UI server (src/weathertop/ui.py) serves the built app, and the API is on the same origin
// (an Ingress splits the host by path, or the UI server forwards the API's paths). In development
// (scripts/run.sh ui-dev) Vite serves the app and forwards the same paths to the API, so the app always calls
// its own origin.
const api = process.env.WEATHERTOP_UI_API_URL ?? "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    port: Number(process.env.WEATHERTOP_UI_DEV_PORT ?? 5173),
    strictPort: true,
    proxy: Object.fromEntries(["/v1", "/openapi.json", "/healthz", "/readyz"].map((p) => [p, api])),
  },
  build: {
    outDir: "dist",
    sourcemap: false,
    // The API reference is a chunk of its own, loaded only on /learn/reference.
    chunkSizeWarningLimit: 1500,
  },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
