import { ArrowRightIcon, CalendarClockIcon, HistoryIcon } from "lucide-react";
import { Link } from "react-router";

import { useApi, type ApiRequest, type ChangeList, type ProviderList, type Schemas } from "@/api/client";
import { ApiCall } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Freshness } from "@/components/Freshness";
import { Loading } from "@/components/Loading";
import { PriceChange } from "@/components/PriceChange";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { formatDay, fromNow, KIND_LABEL, providerLabel } from "@/lib/format";
import { diffCards } from "@/lib/prices";
import { usePageTitle } from "@/lib/title";

const PROVIDERS: ApiRequest = { method: "GET", path: "/v1/providers" };
const SCHEDULED: ApiRequest = { method: "GET", path: "/v1/scheduled" };
const RECENT: ApiRequest = { method: "GET", path: "/v1/changes", query: { order: "desc", limit: 8 } };

type ScheduledList = Schemas["ScheduledList"];

export function Overview() {
  usePageTitle("AI rate cards");
  const providers = useApi<ProviderList>(PROVIDERS);
  return (
    <div className="grid grid-cols-1 gap-10">
      <section className="grid grid-cols-1 gap-3">
        <h1 className="text-3xl font-semibold tracking-tight">AI prices, straight from the source.</h1>
        <p className="max-w-3xl text-muted-foreground">
          Weathertop keeps the full price history of every major AI model, read from the providers themselves, so you can
          price any usage, on any day, accurately. Free public API, no key needed.
        </p>
        <div className="flex flex-wrap gap-3 text-sm">
          <Link className="inline-flex items-center gap-1 font-medium text-primary hover:underline" to="/learn">
            Get started with the API <ArrowRightIcon className="size-4" aria-hidden="true" />
          </Link>
          <Link className="inline-flex items-center gap-1 font-medium text-primary hover:underline" to="/estimate">
            Estimate a cost <ArrowRightIcon className="size-4" aria-hidden="true" />
          </Link>
          <Link className="inline-flex items-center gap-1 font-medium text-primary hover:underline" to="/learn/agents">
            Use it from your AI agent <ArrowRightIcon className="size-4" aria-hidden="true" />
          </Link>
        </div>
      </section>

      <section className="grid grid-cols-1 gap-3" aria-labelledby="providers">
        <div className="flex items-end justify-between gap-4">
          <h2 id="providers" className="text-lg font-semibold">Providers</h2>
          <Freshness meta={providers.data?.meta} />
        </div>
        {providers.isPending ? (
          <Loading rows={3} />
        ) : providers.isError ? (
          <ErrorNotice error={providers.error} />
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {providers.data.providers.map((p) => (
              <Link key={p.id} to={`/rates?provider=${p.id}`} className="rounded-xl focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none">
                <Card className="h-full transition-colors hover:border-primary/50">
                  <CardHeader className="pb-2">
                    <CardTitle className="flex items-center justify-between gap-2 text-base">
                      {p.name}
                      {p.fallback ? (
                        <Badge variant="destructive" title={`${p.name}'s pricing page can't be read right now, so these prices come from genai-prices`}>Third-party</Badge>
                      ) : (
                        <Badge variant="secondary" title={`Prices read from ${p.name}'s own pricing page`}>Official</Badge>
                      )}
                    </CardTitle>
                  </CardHeader>
                  <CardContent className="grid grid-cols-1 gap-1 text-sm text-muted-foreground">
                    <p>
                      <span className="font-medium text-foreground">{p.models}</span> models
                    </p>
                    <p className="truncate">From {p.sources.join(", ")}</p>
                    {p.warnings.length > 0 && <p className="text-xs text-amber-700 dark:text-amber-400">{p.warnings.length} warning(s)</p>}
                  </CardContent>
                </Card>
              </Link>
            ))}
          </div>
        )}
        <ApiCall request={PROVIDERS} response={providers.data} />
      </section>

      <div className="grid grid-cols-1 gap-10 lg:grid-cols-2">
        <Scheduled />
        <Recent />
      </div>
    </div>
  );
}

function Scheduled() {
  const q = useApi<ScheduledList>(SCHEDULED);
  return (
    <section className="grid grid-cols-1 content-start gap-3" aria-labelledby="scheduled">
      <h2 id="scheduled" className="flex items-center gap-2 text-lg font-semibold">
        <CalendarClockIcon className="size-5" aria-hidden="true" /> Coming up
      </h2>
      {q.isPending ? (
        <Loading rows={4} />
      ) : q.isError ? (
        <ErrorNotice error={q.error} />
      ) : q.data.scheduled.length === 0 ? (
        <p className="text-sm text-muted-foreground">No announced price changes.</p>
      ) : (
        <ul className="grid grid-cols-1 gap-2">
          {q.data.scheduled.slice(0, 8).map((s) => (
            <li key={`${s.provider}/${s.model}/${s.effective_from}`} className="rounded-lg border p-3 text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <Link className="font-medium hover:underline" to={`/providers/${s.provider}/models/${encodeURIComponent(s.model)}`}>
                  {s.model_name ?? s.model}
                </Link>
                <span className="text-muted-foreground">
                  {providerLabel(s.provider)} · from {formatDay(s.effective_from)}
                </span>
              </div>
              <PriceChange diffs={diffCards(s.before, s.after)} limit={3} />
            </li>
          ))}
        </ul>
      )}
      <ApiCall request={SCHEDULED} response={q.data} />
    </section>
  );
}

function Recent() {
  const q = useApi<ChangeList>(RECENT);
  return (
    <section className="grid grid-cols-1 content-start gap-3" aria-labelledby="recent">
      <h2 id="recent" className="flex items-center gap-2 text-lg font-semibold">
        <HistoryIcon className="size-5" aria-hidden="true" /> Recent changes
      </h2>
      {q.isPending ? (
        <Loading rows={4} />
      ) : q.isError ? (
        <ErrorNotice error={q.error} />
      ) : q.data.changes.length === 0 ? (
        <p className="text-sm text-muted-foreground">
          No changes seen yet. Weathertop compares each new read of a provider's page with the last one; changes show
          here as they happen.
        </p>
      ) : (
        <ul className="grid grid-cols-1 gap-2">
          {q.data.changes.map((c) => (
            <li key={c.id} className="rounded-lg border p-3 text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span>
                  <Badge variant="outline" className="mr-2">{KIND_LABEL[c.kind] ?? c.kind}</Badge>
                  {c.model && (
                    <Link className="font-medium hover:underline" to={`/providers/${c.provider}/models/${encodeURIComponent(c.model)}`}>
                      {c.model}
                    </Link>
                  )}
                </span>
                <span className="text-muted-foreground">
                  {providerLabel(c.provider)} · {fromNow(c.detected_at)}
                </span>
              </div>
              <PriceChange diffs={diffCards(c.before as never, c.after as never)} limit={3} />
            </li>
          ))}
        </ul>
      )}
      <div className="flex justify-between gap-2">
        <ApiCall request={RECENT} response={q.data} />
      </div>
      <Link className="text-sm text-primary hover:underline" to="/changes">
        All changes
      </Link>
    </section>
  );
}
