// "Show the API call": the request behind a view, as code a reader can paste. Built from the same ApiRequest
// the page sends, so what's shown is exactly what ran.
import { apiOrigin, requestPath, type ApiRequest } from "./client";

export type SnippetLanguage = "curl" | "python" | "typescript";

function json(body: unknown, indent: number): string {
  return JSON.stringify(body, null, 2)
    .split("\n")
    .map((line, i) => (i === 0 ? line : " ".repeat(indent) + line))
    .join("\n");
}

function shellQuote(s: string): string {
  return `'${s.replaceAll("'", `'\\''`)}'`;
}

function pyLiteral(value: unknown, indent = 0): string {
  const pad = " ".repeat(indent + 4);
  const end = " ".repeat(indent);
  if (value === null || value === undefined) return "None";
  if (value === true) return "True";
  if (value === false) return "False";
  if (typeof value === "number") return String(value);
  if (typeof value === "string") return JSON.stringify(value);
  if (Array.isArray(value)) {
    if (value.length === 0) return "[]";
    return `[\n${value.map((v) => pad + pyLiteral(v, indent + 4)).join(",\n")},\n${end}]`;
  }
  const entries = Object.entries(value as Record<string, unknown>);
  if (entries.length === 0) return "{}";
  return `{\n${entries.map(([k, v]) => `${pad}${JSON.stringify(k)}: ${pyLiteral(v, indent + 4)}`).join(",\n")},\n${end}}`;
}

export function snippet(req: ApiRequest, language: SnippetLanguage, origin: string = apiOrigin()): string {
  const url = origin + requestPath(req);
  switch (language) {
    case "curl": {
      if (req.method === "GET") return `curl -s ${shellQuote(url)}`;
      return [
        `curl -s ${shellQuote(url)} \\`,
        `  -H 'content-type: application/json' \\`,
        `  -d ${shellQuote(JSON.stringify(req.body ?? {}))}`,
      ].join("\n");
    }
    case "python": {
      const lines = ["import httpx", ""];
      if (req.method === "GET") {
        lines.push(`r = httpx.get(${JSON.stringify(url)})`);
      } else {
        lines.push(`body = ${pyLiteral(req.body ?? {})}`, `r = httpx.post(${JSON.stringify(url)}, json=body)`);
      }
      lines.push("r.raise_for_status()", "data = r.json()  # prices are decimal strings: Decimal(data[...])");
      return lines.join("\n");
    }
    case "typescript": {
      if (req.method === "GET") {
        return [`const r = await fetch(${JSON.stringify(url)});`, "const data = await r.json();"].join("\n");
      }
      return [
        `const r = await fetch(${JSON.stringify(url)}, {`,
        `  method: "POST",`,
        `  headers: { "content-type": "application/json" },`,
        `  body: JSON.stringify(${json(req.body ?? {}, 2)}),`,
        `});`,
        "const data = await r.json();",
      ].join("\n");
    }
  }
}
