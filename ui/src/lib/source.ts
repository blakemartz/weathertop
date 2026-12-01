// The source code the UI links to (header, footer, the agent skill's install command). The UI server fills in
// the deployment's WEATHERTOP_UI_SOURCE_URL (src/weathertop/ui.py has the same default); empty shows none.
export const PUBLIC_SOURCE_URL = "https://github.com/blakemartz/weathertop";
export const SOURCE_URL_PLACEHOLDER = "__WEATHERTOP_SOURCE_URL__";

/** The source code URL, or null when the deployment shows none. */
export function sourceUrl(): string | null {
  const value = document.querySelector<HTMLMetaElement>('meta[name="weathertop:source-url"]')?.content;
  // Not filled in (tests, or a page not served by the UI server): the default.
  if (value === undefined || value === SOURCE_URL_PLACEHOLDER) return PUBLIC_SOURCE_URL;
  return value.trim() || null;
}

/** Whether the source is on GitHub (the GitHub mark and wording), and its owner/repo there. */
export function gitHubRepository(url: string): string | null {
  const m = /^https:\/\/github\.com\/([^/]+\/[^/]+?)(?:\.git)?\/?$/.exec(url);
  return m?.[1] ?? null;
}
