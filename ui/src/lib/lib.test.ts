import { describe, expect, it } from "vitest";

import { requestPath } from "@/api/client";
import { snippet } from "@/api/snippets";

import { batchFromCsv, parseCsv, resultsCsv, TEMPLATE, toCsv } from "./csv";
import { formatDay, money, perUnit } from "./format";
import { diffCards } from "./prices";

describe("money", () => {
  it("shows the API's decimal exactly, with at least two decimals", () => {
    expect(money("2.5")).toBe("$2.50");
    expect(money("0.000125")).toBe("$0.000125");
    expect(money("1234.5678")).toBe("$1,234.5678");
    expect(money("5")).toBe("$5.00");
    expect(money("0.1")).toBe("$0.10"); // never 0.1 + float noise
    expect(money(null)).toBe("—");
  });
});

describe("format", () => {
  it("shows UTC days as they are, in any time zone", () => {
    expect(formatDay("2026-12-01")).toBe("Dec 1, 2026");
    expect(formatDay(null, "earliest")).toBe("earliest");
  });
  it("names units", () => {
    expect(perUnit(1000000, "tokens")).toBe("1M tokens");
    expect(perUnit(1000, "requests")).toBe("1K requests");
  });
});

describe("requests and snippets", () => {
  const get = { method: "GET" as const, path: "/v1/rates", query: { provider: "openai", as_of: "", include_deprecated: false, kind: ["a", "b"] } };
  it("leaves empty and false values out of the query", () => {
    expect(requestPath(get)).toBe("/v1/rates?provider=openai&kind=a&kind=b");
  });
  it("prints the call that runs", () => {
    expect(snippet(get, "curl", "https://wt.test")).toBe("curl -s 'https://wt.test/v1/rates?provider=openai&kind=a&kind=b'");
    const post = { method: "POST" as const, path: "/v1/estimates", body: { items: [{ model: "it's", usage: { input_tokens: 1 } }] } };
    expect(snippet(post, "curl", "https://wt.test")).toContain(`-d '{"items":[{"model":"it'\\''s","usage":{"input_tokens":1}}]}'`);
    const py = snippet(post, "python", "https://wt.test");
    expect(py).toContain('r = httpx.post("https://wt.test/v1/estimates", json=body)');
    expect(py).toContain('"input_tokens": 1');
    expect(snippet(post, "typescript", "https://wt.test")).toContain('method: "POST"');
  });
});

describe("csv", () => {
  it("parses quotes, doubled quotes and CRLF", () => {
    expect(parseCsv('a,"b,c","d""e"\r\n1,2,3\n')).toEqual([["a", "b,c", 'd"e'], ["1", "2", "3"]]);
    expect(parseCsv(toCsv([["x", 'y,"z"']]))).toEqual([["x", 'y,"z"']]);
  });
  it("turns the template into estimate items", () => {
    const { request, errors } = batchFromCsv(TEMPLATE);
    expect(errors).toEqual([]);
    expect(request.items).toHaveLength(3);
    expect(request.items[2]).toMatchObject({
      id: "team-c-2", provider: "openai", model: "gpt-4o-2024-08-06", timestamp: "2026-10-15",
      usage: { input_tokens: 5000000, cache_read_tokens: 1000000, output_tokens: 900000 }, price_context: { processing: "batch" },
    });
    expect(request.items[0]?.price_context).toBeNull();
  });
  it("says what's wrong, by line", () => {
    const { errors } = batchFromCsv("provider,model,input_tokens\nopenai,gpt-4o,lots\n");
    expect(errors).toEqual(['Line 2: input_tokens is "lots", not a whole number.']);
    expect(batchFromCsv("model\nx\n").errors).toContain('The header has no "provider" column.');
  });
  it("writes results", () => {
    const csv = resultsCsv([{ id: "a", provider: "openai", model: "m", matched_model: "m", rate_date: "2026-11-01", total: "1.5", unpriced: [], warnings: ["w, x"], error: null } as never]);
    expect(csv.split("\r\n")[1]).toBe('a,openai,m,m,2026-11-01,1.5,,"w, x",');
  });
});

describe("diffCards", () => {
  const p = (d: string, v: string) => ({ dimension: d, price_key: d, unit: "tokens", per: 1, price: v, tiers: [] });
  it("lists what changed, standard first, prices compared as numbers", () => {
    const before = { prices: [p("input_tokens", "2.50"), p("output_tokens", "10")], variants: [{ when: { processing: "batch" }, prices: [p("input_tokens", "1.25")] }] };
    const after = { prices: [p("input_tokens", "2.5"), p("output_tokens", "12")], variants: [] };
    expect(diffCards(before, after)).toEqual([
      { dimension: "output_tokens", where: "standard", before: "10", after: "12" },
      { dimension: "input_tokens", where: "processing: batch", before: "1.25", after: null },
    ]);
  });
});
