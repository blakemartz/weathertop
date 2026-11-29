// Run after `vite build` (package.json "build"): refuse a build the UI server couldn't serve correctly.
import { readdirSync, readFileSync, statSync } from "node:fs";

const fail = (message) => {
  console.error(`ERROR ${message}`);
  process.exit(1);
};

const html = readFileSync("dist/index.html", "utf8");
// The CSP (src/weathertop/ui.py) allows no inline script.
if (/<script(?![^>]*\bsrc=)[^>]*>/.test(html)) fail("dist/index.html has an inline script, which the UI's CSP blocks");
if (!html.includes('href="/branding/theme.css"')) fail("dist/index.html lost its /branding/theme.css link");

// The agent skill and its index (src/weathertop/ui.py fills in the skill's origin).
if (!readFileSync("dist/skill.md", "utf8").includes("__WEATHERTOP_ORIGIN__/v1/")) fail("dist/skill.md is missing or has fixed URLs");
if (!readFileSync("dist/llms.txt", "utf8").startsWith("# Weathertop")) fail("dist/llms.txt is missing");

// Tailwind once emitted its base layer but no utilities: an unstyled app that built "fine".
const assets = readdirSync("dist/assets");
const css = assets.filter((f) => /^index-.*\.css$/.test(f));
if (!css.some((f) => readFileSync(`dist/assets/${f}`, "utf8").includes(".flex{")))
  fail("the built stylesheet has no Tailwind utilities (no .flex): rebuild");

const kb = (f) => Math.round(statSync(`dist/assets/${f}`).size / 1024);
const entry = assets.filter((f) => /^index-.*\.js$/.test(f));
console.log(`dist ok: entry ${entry.map((f) => `${f} ${kb(f)} KB`).join(", ")}; ${assets.length} assets`);
