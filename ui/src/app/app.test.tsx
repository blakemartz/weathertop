import { screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { META, mockBackend, problem, PROVIDERS, rateCard, version } from "@/test/backend";
import { skillText } from "@/features/learn/pages";
import { sourceUrl } from "@/lib/source";
import { renderApp } from "@/test/render";

const NO_CHANGES = { changes: [], next_after: null, next_before: null, meta: META };

describe("Overview", () => {
  it("shows the providers, what's coming up, and recent changes, each with its API call", async () => {
    mockBackend({
      "GET /v1/providers": { body: PROVIDERS },
      "GET /v1/scheduled": {
        body: {
          scheduled: [{ provider: "anthropic", model: "claude-x", model_name: "Claude X", effective_from: "2027-01-01", basis: "published", source: "anthropic-docs", before: version("2026-01-01", "5", "25"), after: version("2027-01-01", "6", "25", "scheduled") }],
          meta: META,
        },
      },
      "GET /v1/changes": {
        body: { ...NO_CHANGES, changes: [{ id: 7, detected_at: "2026-11-17T03:00:00Z", source: "anthropic-docs", provider: "anthropic", kind: "price_changed", model: "claude-y", effective_from: "2026-11-17", before: { prices: version(null, "3", "15").prices, variants: [] }, after: { prices: version(null, "4", "15").prices, variants: [] } }] },
      },
    });
    renderApp("/");
    expect(await screen.findByText("Anthropic")).toBeInTheDocument();
    expect(screen.getByText("Third-party")).toBeInTheDocument();
    expect(await screen.findByText("Claude X")).toBeInTheDocument();
    expect(screen.getByText("$6.00")).toBeInTheDocument();
    const recent = (await screen.findByText("claude-y")).closest("li")!;
    expect(within(recent).getByText("Price changed")).toBeInTheDocument();
    expect(within(recent).getByText("▲ up")).toBeInTheDocument();
    expect(screen.getAllByText("Show the API call").length).toBeGreaterThanOrEqual(3);
  });

  it("says plainly when the API is still loading", async () => {
    mockBackend({
      "GET /v1/providers": problem(503, "not_ready", "Rates not loaded yet"),
      "GET /v1/scheduled": problem(503, "not_ready", "Rates not loaded yet"),
      "GET /v1/changes": problem(503, "not_ready", "Rates not loaded yet"),
    });
    renderApp("/");
    await waitFor(() => expect(screen.getAllByText("The rates are still loading")).toHaveLength(3));
  });
});

describe("Rates", () => {
  it("lists rates from the URL's filters, sorts by price, and searches", async () => {
    const { calls } = mockBackend({
      "GET /v1/providers": { body: PROVIDERS },
      "GET /v1/rates": { body: { as_of: "2026-06-01", rates: [rateCard("cheap", "1", "2"), rateCard("dear", "9", "20")], meta: META } },
    });
    const { user } = renderApp("/rates?provider=anthropic&as_of=2026-06-01");
    await screen.findByText("CHEAP");
    const rates = calls.find((c) => new URL(c.url).pathname === "/v1/rates")!;
    expect(new URL(rates.url).search).toBe("?provider=anthropic&as_of=2026-06-01");
    await user.click(screen.getByRole("button", { name: "Input" }));
    await user.click(screen.getByRole("button", { name: "Input" })); // descending
    const rows = screen.getAllByRole("row").slice(1);
    expect(within(rows[0]!).getByText("DEAR")).toBeInTheDocument();
    await user.type(screen.getByPlaceholderText("Search"), "chea");
    expect(screen.queryByText("DEAR")).not.toBeInTheDocument();
    expect(screen.getByText("1 of 2 models")).toBeInTheDocument();
  });
});

describe("Model", () => {
  it("shows the current card, its variants and the history", { timeout: 30_000 }, async () => {
    mockBackend({
      "GET /v1/rates": { body: { as_of: "2026-11-17", rates: [rateCard("claude-opus-4-6")], meta: META } },
      "GET /v1/providers/anthropic/models/claude-opus-4-6/history": {
        body: { provider: "anthropic", model: "claude-opus-4-6", model_name: null, versions: [{ ...version(null, "15", "75"), status: "superseded" }, version("2026-11-17", "5", "25")], meta: META },
      },
      "GET /v1/changes": { body: NO_CHANGES },
    });
    renderApp("/providers/anthropic/models/claude-opus-4-6");
    // The page is a lazy chunk with Recharts, which the first import transforms: slow in a test, not in a browser.
    expect(await screen.findByRole("heading", { name: "CLAUDE-OPUS-4-6" }, { timeout: 20_000 })).toBeInTheDocument();
    expect(screen.getByText('{"processing":"batch"}')).toBeInTheDocument();
    expect(await screen.findByText("superseded")).toBeInTheDocument();
    expect(screen.getByText("$75.00")).toBeInTheDocument();
  });
});

describe("Estimate", () => {
  it("prices a workload and shows each line", async () => {
    const { calls } = mockBackend({
      "GET /v1/providers": { body: PROVIDERS },
      "GET /v1/providers/anthropic/models": { body: { provider: "anthropic", models: [], meta: META } },
      "POST /v1/estimates": {
        body: {
          items: [{ id: "workload", provider: "anthropic", model: "claude-opus-4-6", matched_model: "claude-opus-4-6", rate_date: "2026-11-17", price_context: null, version_effective_from: "2026-11-17", version_effective_to: null, currency: "USD", total: "10", lines: [{ dimension: "input_tokens", quantity: 1000000, priced_as: "input_tokens", unit_price: "5", per: 1000000, tier_above_input_tokens: null, cost: "5" }], unpriced: [], warnings: [], error: null }],
          total: "10", errors: 0, meta: META,
        },
      },
    });
    const { user } = renderApp("/estimate");
    await user.click(await screen.findByRole("button", { name: "Price it" }));
    expect(await screen.findByText("$10.00")).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST")!;
    const body = await post.json();
    expect(body.items[0]).toMatchObject({ provider: "anthropic", model: "claude-opus-4-6", usage: { input_tokens: 1000000, output_tokens: 200000 } });
  });
});

describe("Learn", () => {
  it("renders the reference from the OpenAPI document", async () => {
    mockBackend({
      "GET /openapi.json": {
        body: {
          info: { title: "Weathertop", version: "0.1.0", summary: "Rate cards" },
          paths: { "/v1/rates": { get: { tags: ["rates"], summary: "Rate cards in effect on a date", parameters: [{ name: "provider", in: "query", schema: { anyOf: [{ type: "string" }, { type: "null" }] } }], responses: { "200": { description: "OK", content: { "application/json": { schema: { $ref: "#/components/schemas/RateCardList" } } } } } } } },
          components: { schemas: { RateCardList: { type: "object", properties: { as_of: { type: "string", format: "date" } }, required: ["as_of"] } } },
        },
      },
    });
    renderApp("/learn/reference");
    expect(await screen.findByText("Rate cards in effect on a date", {}, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getAllByText("RateCardList").length).toBeGreaterThan(0);
    expect(screen.getByText("string | null")).toBeInTheDocument();
  });

  it("has a page for each guide, and an unknown path is a 404 page", async () => {
    renderApp("/learn/usage-records");
    expect(await screen.findByRole("heading", { name: "Costing usage records" })).toBeInTheDocument();
    renderApp("/no/such/page");
    await waitFor(() => expect(screen.getByRole("heading", { name: "Page not found" })).toBeInTheDocument());
  });
});

describe("Source code links", () => {
  const meta = (content: string) => {
    const tag = document.createElement("meta");
    tag.name = "weathertop:source-url";
    tag.content = content;
    document.head.append(tag);
    return () => tag.remove();
  };

  it("link to the public repository by default, with the skills CLI's owner/repo", async () => {
    renderApp("/learn/agents");
    expect(await screen.findByRole("heading", { name: "Use with AI agents" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Weathertop on GitHub" })).toHaveAttribute("href", "https://github.com/blakemartz/weathertop");
    expect(screen.getByText("Source code on GitHub")).toBeInTheDocument();
    expect(screen.getByText("npx skills add blakemartz/weathertop")).toBeInTheDocument();
  });

  it("follow a deployment's own repository", async () => {
    const remove = meta("https://git.example.com/tools/weathertop");
    renderApp("/learn/agents");
    expect(await screen.findByRole("heading", { name: "Use with AI agents" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Weathertop's source code" })).toHaveAttribute("href", "https://git.example.com/tools/weathertop");
    expect(screen.getByText("npx skills add https://git.example.com/tools/weathertop")).toBeInTheDocument();
    expect(skillText("https://prices.example.com", sourceUrl())).toContain("source: https://git.example.com/tools/weathertop\n");
    remove();
  });

  it("are all hidden when the deployment names none", async () => {
    const remove = meta("");
    renderApp("/learn/agents");
    expect(await screen.findByRole("heading", { name: "Use with AI agents" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /GitHub|source code/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Source code/)).not.toBeInTheDocument();
    expect(screen.queryByText(/npx skills add/)).not.toBeInTheDocument();
    // The skill the page copies and shows names no repository either.
    const text = skillText("https://prices.example.com", sourceUrl());
    expect(text).not.toContain("github.com");
    expect(text).toContain("homepage: https://prices.example.com\n---");
    remove();
  });
});
