import { readFileSync } from "node:fs";
import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import type { Plugin } from "vite";
import { defineConfig } from "vitest/config";

import { PUBLIC_SOURCE_URL, SOURCE_URL_PLACEHOLDER } from "./src/lib/source";

// In the cluster the UI server (src/weathertop/ui.py) serves the built app, and the API is on the same origin
// (an Ingress splits the host by path, or the UI server forwards the API's paths). In development
// (scripts/run.sh ui-dev) Vite serves the app and forwards the same paths to the API, so the app always calls
// its own origin.
const api = process.env.WEATHERTOP_UI_API_URL ?? "http://127.0.0.1:8000";

// The agent skill (skills/weathertop/SKILL.md, written for the public instance) is served at /skill.md with
// its URLs pointing at whichever deployment serves it: the build writes __WEATHERTOP_ORIGIN__ in their place,
// and the UI server fills in the origin asked for (src/weathertop/ui.py), as it does for index.html. The app
// imports the text as "virtual:agent-skill" (the Learn page's copy button). The source code URL is filled in
// the same way (WEATHERTOP_UI_SOURCE_URL); in development, from the environment.
const SKILL = fileURLToPath(new URL("../skills/weathertop/SKILL.md", import.meta.url));
const PUBLIC_ORIGIN = "https://weathertop.info";

function agentSkill(): Plugin {
  const skill = (origin: string, source: string) =>
    readFileSync(SKILL, "utf8").replaceAll(PUBLIC_ORIGIN, origin).replaceAll(PUBLIC_SOURCE_URL, source);
  const devSource = process.env.WEATHERTOP_UI_SOURCE_URL ?? PUBLIC_SOURCE_URL;
  const id = "virtual:agent-skill";
  return {
    name: "weathertop-agent-skill",
    resolveId: (source) => (source === id ? `\0${id}` : undefined),
    load(resolved) {
      if (resolved !== `\0${id}`) return undefined;
      this.addWatchFile(SKILL);
      return `export default ${JSON.stringify(readFileSync(SKILL, "utf8"))};`;
    },
    configureServer(server) {
      server.middlewares.use("/skill.md", (req, res) => {
        res.setHeader("content-type", "text/markdown; charset=utf-8");
        res.end(skill(`http://${req.headers.host}`, devSource));
      });
    },
    transformIndexHtml(html, ctx) {
      return ctx.server ? html.replaceAll(SOURCE_URL_PLACEHOLDER, devSource) : html;
    },
    generateBundle() {
      this.emitFile({ type: "asset", fileName: "skill.md", source: skill("__WEATHERTOP_ORIGIN__", SOURCE_URL_PLACEHOLDER) });
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), agentSkill()],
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
