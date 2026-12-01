import type { ComponentType, ReactNode } from "react";
import { Link } from "react-router";

import { CodeBlock } from "@/components/ApiCall";
import { CopyButton } from "@/components/CopyButton";
import { gitHubRepository, PUBLIC_SOURCE_URL, sourceUrl } from "@/lib/source";
import { usePageTitle } from "@/lib/title";

import skillSource from "virtual:agent-skill";

import { Example } from "./Example";

// The docs (Learn), structured by purpose: a tutorial (Get started), explanation (Concepts), how-to guides, and
// reference (the API reference and Errors). Code samples are in examples.json and tested (tests/test_ui_examples.py).

function Prose({ title, lead, children }: { title: string; lead?: ReactNode; children: ReactNode }) {
  usePageTitle(title);
  return (
    <article className="max-w-3xl text-[15px] leading-7 [&_:not(pre)>code]:rounded [&_:not(pre)>code]:bg-muted [&_:not(pre)>code]:px-1 [&_:not(pre)>code]:py-0.5 [&_:not(pre)>code]:font-mono [&_:not(pre)>code]:text-[13px] [&_h2]:mt-10 [&_h2]:mb-3 [&_h2]:text-xl [&_h2]:font-semibold [&_h3]:mt-6 [&_h3]:mb-2 [&_h3]:font-semibold [&_li]:my-1 [&_ol]:list-decimal [&_ol]:pl-6 [&_p]:my-3 [&_table]:my-4 [&_table]:block [&_table]:w-full [&_table]:overflow-x-auto [&_table]:text-sm [&_td]:border-t [&_td]:py-1.5 [&_td]:pr-4 [&_td]:align-top [&_th]:pr-4 [&_th]:text-left [&_th]:font-medium [&_ul]:list-disc [&_ul]:pl-6">
      <h1 className="text-3xl font-semibold tracking-tight">{title}</h1>
      {lead && <p className="text-lg text-muted-foreground">{lead}</p>}
      {children}
    </article>
  );
}

const A = ({ to, children }: { to: string; children: ReactNode }) => (
  <Link className="text-primary hover:underline" to={to}>{children}</Link>
);

function GetStarted() {
  return (
    <Prose title="Get started" lead="Three calls cover most uses: a model's prices today, its prices on another day, and the cost of usage.">
      <p>
        The API is plain HTTP and JSON on this host, with no key needed: the data is public list prices. Every response
        is JSON, prices are <strong>decimal strings in USD</strong> (parse them as decimals, never as floats), and every
        error is <code>application/problem+json</code> with a stable <code>code</code>. Press <em>Run it</em> to send a sample from this page.
      </p>
      <h2>1. A model's prices today</h2>
      <p>
        Ask for a provider and a model. The answer is a <em>rate card</em>: the version of the model's prices in effect on the
        day, with its standard prices, any variants (batch, flex…) and long-context tiers.
      </p>
      <Example name="rates" />
      <p>
        <code>"price": "5", "per": 1000000</code> is $5 per 1M tokens. A model can be asked for by any id it goes by: a
        dated snapshot, a Vertex AI path, an alias.
      </p>
      <Example name="rates_dated_id" />
      <h2>2. Prices on another day</h2>
      <p>
        Add <code>as_of</code> (a UTC day) for the prices in effect then, past or announced. <A to="/learn/past-prices">Pricing past usage</A> explains how far back history goes and how sure each date is.
      </p>
      <Example name="rates_past" />
      <h2>3. The cost of usage</h2>
      <p>
        Send usage records, each with its date, and get each one priced at the rates of that date, line by line. One call
        takes many records, up to the server's limit (a larger batch gets a <code>too_many_items</code> error that names
        it), so a month of usage takes a few requests.
      </p>
      <Example name="estimate" />
      <h2>Next</h2>
      <ul>
        <li><A to="/learn/concepts">Concepts</A>: versions, how start dates are known, variants and tiers.</li>
        <li><A to="/learn/usage-records">Costing usage records</A>: mapping Anthropic and OpenAI usage into buckets.</li>
        <li><A to="/learn/reference">The API reference</A>: every endpoint, with a client to try them.</li>
        <li><A to="/learn/agents">Use with AI agents</A>: all of this as one Markdown page for your agent.</li>
        <li>The dashboards (<A to="/rates">Rates</A>, <A to="/changes">Changes</A>, <A to="/estimate">Estimate</A>) each show the API call behind them.</li>
      </ul>
    </Prose>
  );
}

function Concepts() {
  return (
    <Prose title="Concepts" lead="What makes prices subtle, and how the API says it.">
      <h2>Providers, models and sources</h2>
      <p>
        A <em>provider</em> is who bills the usage: <code>anthropic</code> (the Anthropic API) and <code>google-vertex</code>{" "}
        (Claude through Google Cloud) are different providers for the same model, and can price it differently. Each
        provider's prices come from its official pricing pages (<A to="/sources">Sources</A>). If a provider's page can't
        be read, its prices come from genai-prices, a third-party dataset, until it can: the provider is marked
        Third-party (<code>fallback: true</code> in the API).
      </p>
      <Example name="providers" />
      <h2>Versions</h2>
      <p>
        A model's prices over time are a list of <em>versions</em>, each in effect over <code>[effective_from, effective_to)</code>{" "}
        (UTC days; <code>null</code> means unbounded). A version is <code>current</code>, <code>superseded</code> or{" "}
        <code>scheduled</code>: providers announce changes ahead ("$4.00 starting December 1"), and those are served too.
      </p>
      <Example name="history" />
      <h2>How a start date is known: basis</h2>
      <table>
        <thead><tr><th>basis</th><th>Meaning</th></tr></thead>
        <tbody>
          <tr><td><code>published</code></td><td>The provider states the date.</td></tr>
          <tr><td><code>observed</code></td><td>First seen in a dated copy of the provider's page (our own stored reads, or GitHub's commit history for Copilot). The price was in effect at least from then, perhaps earlier.</td></tr>
          <tr><td><code>secondary</code></td><td>From genai-prices' history (third-party), before Weathertop read the official page.</td></tr>
          <tr><td><code>unknown</code></td><td>The earliest known price; when it started isn't recorded.</td></tr>
        </tbody>
      </table>
      <h2>Variants and price_context</h2>
      <p>
        Some requests are priced differently: batch, a service tier (flex, priority), Anthropic's fast mode, a regional
        endpoint, Devin Enterprise. A version lists these as <em>variants</em>, with only the prices that differ. Ask for one
        with <code>price_context</code> in an estimate, e.g. <code>{`{"processing": "batch"}`}</code>; keys combine.
      </p>
      <h2>Long-context tiers</h2>
      <p>
        A price with <code>tiers</code> switches the <strong>whole request</strong> to the tier's rate once its total input
        tokens exceed <code>above_input_tokens</code> (as Anthropic, Gemini and OpenAI bill long context).
      </p>
      <Example name="estimate_variants" />
      <h2>Usage buckets</h2>
      <p>
        Usage in an estimate is in <em>disjoint</em> buckets: each token in exactly one, the most specific that applies.
        Uncached input is <code>input_tokens</code>, cached input is <code>cache_read_tokens</code>. A bucket with no
        price of its own is priced as its nearest parent (<code>priced_as</code> says which), and usage with no price at all
        is listed in <code>unpriced</code>, never silently counted as zero.
      </p>
      <Example name="dimensions" />
      <h2>Changes</h2>
      <p>
        Weathertop reads each provider's pages hourly and keeps every distinct result. Comparing a read with the previous
        one gives the <A to="/changes">change feed</A>: prices changed, models added or removed, schedules announced or
        withdrawn. A reformatted price ("2.5" for "2.50") isn't a change.
      </p>
    </Prose>
  );
}

function UsageRecords() {
  return (
    <Prose title="Costing usage records" lead="Price a month of usage at the rates of each day it happened.">
      <ol>
        <li>Export usage records with, for each: the provider, the model id as your logs have it, when it happened, and token counts.</li>
        <li>Map the counts into Weathertop's buckets (below). Getting this right matters more than anything else.</li>
        <li>Send them to <code>POST /v1/estimates</code>, in batches up to the server's limit. One bad record doesn't fail the batch: it gets an <code>error</code>.</li>
        <li>Sum the <code>total</code>s however you attribute spend (per team, project or customer). Check <code>warnings</code> and <code>unpriced</code>: they say what couldn't be priced as asked.</li>
      </ol>
      <h2>Anthropic usage</h2>
      <table>
        <thead><tr><th>Anthropic's field</th><th>Weathertop bucket</th></tr></thead>
        <tbody>
          <tr><td><code>input_tokens</code></td><td><code>input_tokens</code></td></tr>
          <tr><td><code>cache_read_input_tokens</code></td><td><code>cache_read_tokens</code></td></tr>
          <tr><td><code>cache_creation.ephemeral_5m_input_tokens</code></td><td><code>cache_write_tokens</code></td></tr>
          <tr><td><code>cache_creation.ephemeral_1h_input_tokens</code></td><td><code>cache_write_1h_tokens</code></td></tr>
          <tr><td><code>output_tokens</code></td><td><code>output_tokens</code></td></tr>
        </tbody>
      </table>
      <h2>OpenAI usage</h2>
      <p>
        OpenAI counts cached tokens <em>inside</em> its <code>input_tokens</code>. Send <code>input_tokens − cached_tokens</code> as{" "}
        <code>input_tokens</code>, and <code>cached_tokens</code> as <code>cache_read_tokens</code>, or the cached part is
        billed twice.
      </p>
      <h2>Claude through Vertex AI</h2>
      <p>
        Usage that went through Google Cloud is <code>provider: "google-vertex"</code>, priced at Google's rates.
        Vertex model paths such as <code>publishers/anthropic/models/claude-opus-4-6@20260301</code> are matched. A
        regional (non-global) endpoint is <code>{`"price_context": {"region": "regional"}`}</code>.
      </p>
      <h2>A batch</h2>
      <Example name="estimate_variants" />
      <p>
        The <A to="/estimate">Estimate</A> page does the same from a CSV in the browser, and downloads the results.
      </p>
    </Prose>
  );
}

function PastPrices() {
  return (
    <Prose title="Pricing past usage" lead="as_of, history, and how far back the providers' own prices go.">
      <p>
        <code>GET /v1/rates?as_of=YYYY-MM-DD</code> and every estimate item's <code>timestamp</code> pick the version in
        effect on that UTC day. The rate card says which version it used (<code>effective_from</code>, <code>basis</code>,{" "}
        <code>source</code>), so a cost can be re-run later and explained.
      </p>
      <Example name="rates_past" />
      <h2>How far back</h2>
      <ul>
        <li>From the day Weathertop first read a provider's page, its own prices (<code>observed</code>, or <code>published</code> when the provider dates a change).</li>
        <li>GitHub Copilot's prices from GitHub's git history, from 2026-04-27.</li>
        <li>Before that, genai-prices' history, labelled <code>secondary</code>.</li>
      </ul>
      <h2>Announced prices</h2>
      <p>Providers announce changes ahead; those are scheduled versions, and the next few are listed here:</p>
      <Example name="scheduled" />
    </Prose>
  );
}

function FollowingChanges() {
  return (
    <Prose title="Following changes" lead="Poll the change feed and act on what's new.">
      <p>
        <code>GET /v1/changes</code> lists changes oldest first, each with an increasing <code>id</code>. Keep the last id
        you've handled and ask for what comes after it; <code>next_after</code> says when there's more than one page.
      </p>
      <Example name="changes_follow" />
      <p>
        Each change has its <code>kind</code>, the model, the day it takes effect, and the prices before and after. Filter with <code>provider</code>, <code>model</code> and <code>kind</code> (repeatable). For a page of the
        latest, newest first:
      </p>
      <Example name="changes_recent" />
    </Prose>
  );
}

// The skill is written for the public instance and repository; here it points at the deployment showing it and
// its source code link, or leaves out the lines naming the repository when there is none, as /skill.md does.
export function skillText(origin: string, source: string | null): string {
  const text = skillSource.replaceAll("https://weathertop.info", origin);
  if (source) return text.replaceAll(PUBLIC_SOURCE_URL, source);
  return text.split("\n").filter((line) => !line.includes(PUBLIC_SOURCE_URL)).join("\n").replace(/\n{3,}/g, "\n\n");
}
const skill = () => skillText(window.location.origin, sourceUrl());

function Agents() {
  const origin = window.location.origin;
  const source = sourceUrl();
  // The skills CLI takes owner/repo on GitHub, or any git URL.
  const installFrom = source && (gitHubRepository(source) ?? source);
  return (
    <Prose title="Use with AI agents" lead="One Markdown page teaches an agent the whole API: what to call, the rules for money and dates, and what each error means.">
      <p>
        The page is an <a className="text-primary hover:underline" href="https://agentskills.io" target="_blank" rel="noreferrer">Agent Skills</a>{" "}
        <code>SKILL.md</code>, so agents that support skills load it when a question is about AI prices or costs. Any other agent can take it as plain context.
      </p>
      <div className="not-prose my-4 flex flex-wrap items-center gap-3">
        <CopyButton text={skill()} caption="Copy as Markdown" label="Copy the agent skill as Markdown" variant="default" />
        <a className="text-sm text-primary hover:underline" href="/skill.md" target="_blank" rel="noreferrer">Open /skill.md</a>
      </div>
      <h2>Install it as a skill</h2>
      <p>For Claude Code, in your home folder (every project) or a project's <code>.claude/skills/</code>:</p>
      <CodeBlock code={`mkdir -p ~/.claude/skills/weathertop\ncurl -fsSL ${origin}/skill.md -o ~/.claude/skills/weathertop/SKILL.md`} />
      {installFrom && (
        <>
          <p>
            For Codex, Cursor, OpenCode and the other agents the <code>skills</code> CLI supports, from the
            repository (it asks which agents; <code>-g</code> installs it for your user rather than the project):
          </p>
          <CodeBlock code={`npx skills add ${installFrom}`} />
          {source === PUBLIC_SOURCE_URL && origin !== "https://weathertop.info" && (
            <p>That copy points at the public instance, weathertop.info; the <code>curl</code> above gets one that points here.</p>
          )}
        </>
      )}
      <h2>Or paste it in</h2>
      <p>
        In a chat, paste the copied Markdown before your question, or tell the agent to read <code>{origin}/skill.md</code>.
        For a tool that reads <a className="text-primary hover:underline" href="https://llmstxt.org" target="_blank" rel="noreferrer">llms.txt</a>,
        it's at <code>{origin}/llms.txt</code>, and the full contract is <code>{origin}/openapi.json</code>.
      </p>
      <details className="my-4 rounded-lg border p-3">
        <summary className="cursor-pointer text-sm font-medium">What the skill says</summary>
        <div className="mt-3"><CodeBlock code={skill()} /></div>
      </details>
    </Prose>
  );
}

const ERRORS: [string, number, string][] = [
  ["not_ready", 503, "The service has just started and hasn't read its sources yet. Retry after a short wait."],
  ["unknown_provider", 404, "No such provider. GET /v1/providers lists them."],
  ["unknown_model", 404, "No model of that provider matches the id. GET /v1/providers/{provider}/models lists them."],
  ["invalid_request", 422, "A parameter or the body is malformed; `errors` lists each problem with its location."],
  ["too_many_items", 422, "An estimate with more items than the server allows (its message gives the limit): split it."],
  ["not_found", 404, "No such path."],
  ["internal_error", 500, "A bug on our side. Retrying won't help; tell us."],
];

function Errors() {
  return (
    <Prose title="Errors" lead="Every error is application/problem+json (RFC 9457) with a stable code.">
      <p>
        Match on <code>code</code>, not on <code>title</code> or <code>detail</code>, which are for people and may change.
        In an estimate, an item that can't be priced has its own <code>error</code> and the rest of the batch is priced.
      </p>
      <table>
        <thead><tr><th>code</th><th>Status</th><th>Meaning</th></tr></thead>
        <tbody>
          {ERRORS.map(([code, status, meaning]) => (
            <tr key={code}><td><code>{code}</code></td><td>{status}</td><td>{meaning}</td></tr>
          ))}
        </tbody>
      </table>
      <Example name="error_unknown_model" />
    </Prose>
  );
}

export const LEARN_PAGES: { slug: string; title: string; Page: ComponentType }[] = [
  { slug: "", title: "Get started", Page: GetStarted },
  { slug: "concepts", title: "Concepts", Page: Concepts },
  { slug: "usage-records", title: "Usage records", Page: UsageRecords },
  { slug: "past-prices", title: "Pricing past usage", Page: PastPrices },
  { slug: "changes", title: "Following changes", Page: FollowingChanges },
  { slug: "errors", title: "Errors", Page: Errors },
  { slug: "agents", title: "Use with AI agents", Page: Agents },
];
