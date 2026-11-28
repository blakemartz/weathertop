import { useMemo } from "react";
import { Link, useParams } from "react-router";
import { CartesianGrid, Legend, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { useApi, type ApiRequest, type ChangeList, type History, type RateCardList, type Version } from "@/api/client";
import { ApiCall } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Freshness } from "@/components/Freshness";
import { Loading } from "@/components/Loading";
import { PageHeader } from "@/components/PageHeader";
import { PriceChange } from "@/components/PriceChange";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { BASIS_LABEL, BASIS_SHORT, dimensionLabel, formatDay, fromNow, KIND_LABEL, money, perUnit, plot, providerLabel, todayUtc } from "@/lib/format";
import { diffCards, HEADLINE, ordered, priceOf, whenLabel } from "@/lib/prices";
import { useParam } from "@/lib/useParam";

const SERIES = [
  { key: "input_tokens", label: "Input", color: "var(--chart-1)", dash: undefined },
  { key: "output_tokens", label: "Output", color: "var(--chart-2)", dash: "6 3" },
  { key: "cache_read_tokens", label: "Cached input", color: "var(--chart-3)", dash: "2 3" },
] as const;

const DAY = 86_400_000;

function ms(day: string): number {
  return Date.parse(`${day}T00:00:00Z`);
}

export function ModelPage() {
  const { provider = "", model = "" } = useParams();
  const [asOf] = useParam("as_of");
  const cardReq: ApiRequest = { method: "GET", path: "/v1/rates", query: { provider, model, as_of: asOf } };
  const historyReq: ApiRequest = { method: "GET", path: `/v1/providers/${provider}/models/${encodeURIComponent(model)}/history` };
  const card = useApi<RateCardList>(cardReq);
  const history = useApi<History>(historyReq);
  const rate = card.data?.rates[0];

  if (card.isError) return <ErrorNotice error={card.error} title="This model couldn't be loaded" />;
  if (card.isPending || !rate) return <Loading rows={10} />;

  const v = rate.version;
  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title={rate.model_name ?? rate.model}
        description={
          <>
            <span className="font-mono">{rate.model}</span> · {providerLabel(rate.provider)}
            {rate.context_window ? ` · ${rate.context_window.toLocaleString()}-token context` : ""}
          </>
        }
      >
        <div className="flex flex-wrap gap-2">
          {rate.deprecated && <Badge variant="outline">Deprecated</Badge>}
          {rate.retires_on && <Badge variant="destructive">Retires {formatDay(rate.retires_on)}</Badge>}
          <Badge variant="secondary">Source: {rate.source}</Badge>
        </div>
      </PageHeader>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">Prices {asOf ? `on ${formatDay(asOf)}` : "today"}</CardTitle>
            <p className="text-xs text-muted-foreground">
              In effect since {formatDay(v.effective_from, "the earliest known date")} ({BASIS_LABEL[v.basis]?.toLowerCase()})
              {v.effective_to ? `, until ${formatDay(v.effective_to)}` : ""}.
            </p>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Usage</TableHead>
                  <TableHead className="text-right">Price</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {ordered(v.prices).map((p) => (
                  <TableRow key={p.price_key}>
                    <TableCell>
                      {dimensionLabel(p.dimension)}
                      {p.tiers?.map((t) => (
                        <div key={t.above_input_tokens} className="text-xs text-muted-foreground">
                          above {t.above_input_tokens.toLocaleString()} input tokens
                        </div>
                      ))}
                    </TableCell>
                    <TableCell className="text-right font-mono tabular-nums">
                      {money(p.price)}
                      <div className="text-xs text-muted-foreground">per {perUnit(p.per, p.unit)}</div>
                      {p.tiers?.map((t) => (
                        <div key={t.above_input_tokens}>{money(t.price)}</div>
                      ))}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {v.variants && v.variants.length > 0 && (
              <div className="grid grid-cols-1 gap-2">
                <h3 className="text-sm font-medium">Variants</h3>
                <p className="text-xs text-muted-foreground">
                  Send these as <code>price_context</code> in an estimate. Only the prices that differ are listed.
                </p>
                {v.variants.map((variant) => (
                  <div key={whenLabel(variant.when)} className="rounded-md border p-2 text-sm">
                    <code className="text-xs">{JSON.stringify(variant.when)}</code>
                    <ul className="mt-1 grid gap-0.5">
                      {ordered(variant.prices).map((p) => (
                        <li key={p.price_key} className="flex justify-between gap-2">
                          <span className="text-muted-foreground">{dimensionLabel(p.dimension)}</span>
                          <span className="font-mono">{money(p.price)}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            )}
            {rate.notes && rate.notes.length > 0 && (
              <div className="grid grid-cols-1 gap-1">
                <h3 className="text-sm font-medium">What the provider's page says</h3>
                <ul className="list-disc pl-5 text-xs text-muted-foreground">
                  {rate.notes.map((n) => (
                    <li key={n}>{n}</li>
                  ))}
                </ul>
              </div>
            )}
            {rate.source_url && (
              <a className="text-xs text-primary hover:underline" href={rate.source_url} target="_blank" rel="noreferrer">
                The provider's pricing page
              </a>
            )}
            <ApiCall request={cardReq} response={card.data} />
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">Price history</CardTitle>
            <p className="text-xs text-muted-foreground">
              Per 1M tokens. The shaded area is announced but not yet in effect.
            </p>
          </CardHeader>
          <CardContent className="grid grid-cols-1 gap-4">
            {history.isPending ? (
              <Loading rows={6} />
            ) : history.isError ? (
              <ErrorNotice error={history.error} />
            ) : (
              <>
                <HistoryChart versions={history.data.versions} />
                <VersionsTable versions={history.data.versions} />
                <Freshness meta={history.data.meta} />
              </>
            )}
            <ApiCall request={historyReq} response={history.data} />
          </CardContent>
        </Card>
      </div>

      <ModelChanges provider={provider} model={rate.model} />
    </div>
  );
}

function HistoryChart({ versions }: { versions: Version[] }) {
  const today = todayUtc();
  const { data, series, domain } = useMemo(() => {
    const dated = versions.map((v) => v.effective_from).filter((d): d is string => !!d).map(ms);
    const first = dated.length ? Math.min(...dated) : ms(today);
    const start = Math.min(first - 90 * DAY, ms(today) - 365 * DAY);
    const end = Math.max(ms(today), ...dated) + 60 * DAY;
    const points = versions.map((v) => {
      const point: Record<string, number | string | null> = { t: v.effective_from ? ms(v.effective_from) : start, basis: v.basis };
      for (const s of SERIES) {
        point[s.key] = plot(priceOf(v, s.key));
        point[`${s.key}:text`] = priceOf(v, s.key);
      }
      return point;
    });
    if (points.length) points.push({ ...points[points.length - 1], t: end });
    const present = SERIES.filter((s) => points.some((p) => p[s.key] !== null));
    return { data: points, series: present, domain: [start, end] as [number, number] };
  }, [versions, today]);

  if (!series.length) return <p className="text-sm text-muted-foreground">No token prices to chart for this model.</p>;
  const tick = (t: number) => new Date(t).toLocaleDateString("en-US", { month: "short", year: "2-digit", timeZone: "UTC" });
  return (
    <div className="h-64 w-full" role="img" aria-label="Step chart of the model's token prices over time; the table below lists the same versions">
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
          <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
          <XAxis dataKey="t" type="number" domain={domain} scale="time" tickFormatter={tick} tick={{ fontSize: 11 }} stroke="var(--muted-foreground)" />
          <YAxis tickFormatter={(v: number) => `$${v}`} tick={{ fontSize: 11 }} width={56} stroke="var(--muted-foreground)" />
          <ReferenceArea x1={ms(today)} x2={domain[1]} fill="var(--muted)" fillOpacity={0.6} />
          <ReferenceLine x={ms(today)} stroke="var(--muted-foreground)" strokeDasharray="2 2" label={{ value: "today", fontSize: 11, position: "insideTopLeft" }} />
          <Tooltip
            labelFormatter={(t) => new Date(Number(t)).toLocaleDateString("en-US", { dateStyle: "medium", timeZone: "UTC" })}
            formatter={(_value, name, item) => {
              const s = SERIES.find((x) => x.label === name);
              const text = s ? (item.payload as Record<string, string | null>)[`${s.key}:text`] : null;
              return [money(text), name];
            }}
            contentStyle={{ background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }}
          />
          <Legend wrapperStyle={{ fontSize: 12 }} />
          {series.map((s) => (
            <Line key={s.key} type="stepAfter" dataKey={s.key} name={s.label} stroke={s.color} strokeWidth={2} strokeDasharray={s.dash} dot={false} connectNulls isAnimationActive={false} />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

function VersionsTable({ versions }: { versions: Version[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow>
          <TableHead>From</TableHead>
          <TableHead>Status</TableHead>
          <TableHead>How the date is known</TableHead>
          <TableHead>What changed</TableHead>
          {HEADLINE.map((d) => (
            <TableHead key={d} className="text-right">
              {dimensionLabel(d)}
            </TableHead>
          ))}
        </TableRow>
      </TableHeader>
      <TableBody>
        {[...versions].reverse().map((v, i, all) => (
          <TableRow key={`${v.effective_from}-${i}`} className="align-top">
            <TableCell className="whitespace-nowrap">{formatDay(v.effective_from, "earliest known")}</TableCell>
            <TableCell>
              <Badge variant={v.status === "current" ? "default" : v.status === "scheduled" ? "secondary" : "outline"}>{v.status}</Badge>
            </TableCell>
            <TableCell className="text-xs text-muted-foreground" title={BASIS_LABEL[v.basis]}>
              {BASIS_SHORT[v.basis] ?? v.basis} · {v.source}
            </TableCell>
            <TableCell className="max-w-64 text-xs text-muted-foreground">
              <VersionChange before={all[i + 1]} after={v} />
            </TableCell>
            {HEADLINE.map((d) => (
              <TableCell key={d} className="text-right font-mono tabular-nums">
                {money(priceOf(v, d))}
              </TableCell>
            ))}
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

/** What a version changed from the one before it, in words: prices, tiers, variants. */
function VersionChange({ before, after }: { before: Version | undefined; after: Version }) {
  if (!before) return <>first known prices</>;
  const parts: string[] = [];
  for (const d of diffCards(before, after)) {
    const where = d.where === "standard" ? "" : ` (${d.where})`;
    if (d.before === null) parts.push(`${dimensionLabel(d.dimension)}${where} added`);
    else if (d.after === null) parts.push(`${dimensionLabel(d.dimension)}${where} removed`);
    else parts.push(`${dimensionLabel(d.dimension)}${where} ${money(d.before)} → ${money(d.after)}`);
  }
  for (const p of after.prices) {
    const old = before.prices.find((q) => q.dimension === p.dimension);
    const was = JSON.stringify(old?.tiers ?? []);
    const now = JSON.stringify(p.tiers ?? []);
    if (old && was !== now) parts.push(`${dimensionLabel(p.dimension)} long-context tier ${p.tiers?.length ? (old.tiers?.length ? "changed" : "added") : "removed"}`);
  }
  return <>{parts.length ? parts.slice(0, 4).join("; ") + (parts.length > 4 ? `; and ${parts.length - 4} more` : "") : "no price change"}</>;
}

function ModelChanges({ provider, model }: { provider: string; model: string }) {
  const req: ApiRequest = { method: "GET", path: "/v1/changes", query: { provider, model, order: "desc", limit: 20 } };
  const q = useApi<ChangeList>(req);
  return (
    <section className="grid grid-cols-1 gap-3" aria-labelledby="model-changes">
      <h2 id="model-changes" className="text-lg font-semibold">Changes seen</h2>
      {q.isPending ? (
        <Loading rows={2} />
      ) : q.isError ? (
        <ErrorNotice error={q.error} />
      ) : q.data.changes.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          None since Weathertop started reading this provider's page. <Link className="text-primary hover:underline" to="/learn/concepts">What counts as a change</Link>
        </p>
      ) : (
        <ul className="grid grid-cols-1 gap-2">
          {q.data.changes.map((c) => (
            <li key={c.id} className="rounded-lg border p-3 text-sm">
              <Badge variant="outline">{KIND_LABEL[c.kind] ?? c.kind}</Badge>{" "}
              <span className="text-muted-foreground">
                seen {fromNow(c.detected_at)}, effective {formatDay(c.effective_from)}
              </span>
              <PriceChange diffs={diffCards(c.before as never, c.after as never)} />
            </li>
          ))}
        </ul>
      )}
      <ApiCall request={req} response={q.data} />
    </section>
  );
}
