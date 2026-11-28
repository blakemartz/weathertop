import { PlayIcon } from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useLocation } from "react-router";

import { send, useApi, type ApiRequest } from "@/api/client";
import { snippet, type SnippetLanguage } from "@/api/snippets";
import { CodeBlock } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Loading } from "@/components/Loading";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { usePageTitle } from "@/lib/title";
import { cn } from "@/lib/utils";

import { operationAnchor, type OpenApi, type Operation, type Parameter, type Schema } from "./openapi";

/**
 * The API reference, rendered from this server's /openapi.json (so it always matches the API it's served with).
 * Our own renderer (docs/ui.md): the app makes no external calls and keeps its bundle small. Every operation can be tried from here, and shows the call as code.
 */
export default function Reference() {
  usePageTitle("API reference");
  const doc = useApi<OpenApi>({ method: "GET", path: "/openapi.json" }, { staleTime: Infinity });
  const location = useLocation();
  const ops = useMemo(() => (doc.data ? operations(doc.data) : []), [doc.data]);

  // "#GET /v1/providers/openai/models/gpt-4o/history" (from "Show the API call") scrolls to its operation.
  useEffect(() => {
    if (!ops.length || !location.hash) return;
    const wanted = decodeURIComponent(location.hash.slice(1));
    const [method = "", path = ""] = wanted.split(" ");
    const hit = ops.find((o) => o.method === method.toLowerCase() && pathPattern(o.path).test(path.split("?")[0] ?? ""))
      ?? ops.find((o) => operationAnchor(o.method, o.path) === wanted);
    if (hit) document.getElementById(operationAnchor(hit.method, hit.path))?.scrollIntoView();
  }, [ops, location.hash]);

  if (doc.isPending) return <Loading rows={10} label="Loading the API reference" />;
  if (doc.isError) return <ErrorNotice error={doc.error} />;

  const tags = [...new Set(ops.map((o) => o.op.tags?.[0] ?? "other"))];
  return (
    <div className="grid grid-cols-1 gap-8 xl:grid-cols-[minmax(0,1fr)_14rem]">
      <div className="min-w-0">
        <h1 className="text-3xl font-semibold tracking-tight">{doc.data.info.title} API reference</h1>
        <p className="mt-2 max-w-3xl text-muted-foreground">{doc.data.info.summary}</p>
        <p className="mt-2 max-w-3xl text-sm text-muted-foreground"><Inline text={doc.data.info.description} /></p>
        <p className="mt-2 text-sm">
          Version {doc.data.info.version} ·{" "}
          <a className="text-primary hover:underline" href="/openapi.json" download="weathertop-openapi.json">
            Download the OpenAPI document
          </a>
        </p>
        {tags.map((tag) => (
          <section key={tag} aria-labelledby={`tag-${tag}`} className="mt-10">
            <h2 id={`tag-${tag}`} className="mb-4 text-xl font-semibold capitalize">{tag}</h2>
            <div className="grid grid-cols-1 gap-6">
              {ops.filter((o) => (o.op.tags?.[0] ?? "other") === tag).map((o) => (
                <OperationView key={`${o.method} ${o.path}`} doc={doc.data} method={o.method} path={o.path} op={o.op} />
              ))}
            </div>
          </section>
        ))}
        <section aria-labelledby="schemas" className="mt-12">
          <h2 id="schemas" className="mb-4 text-xl font-semibold">Schemas</h2>
          <div className="grid grid-cols-1 gap-3">
            {Object.entries(doc.data.components?.schemas ?? {}).map(([name, schema]) => (
              <details key={name} id={`schema-${name}`} className="rounded-lg border p-3">
                <summary className="cursor-pointer font-mono text-sm font-medium">{name}</summary>
                {schema.description && <p className="mt-2 text-sm text-muted-foreground">{schema.description}</p>}
                <SchemaView doc={doc.data} schema={schema} />
              </details>
            ))}
          </div>
        </section>
      </div>
      <nav aria-label="Operations" className="hidden xl:sticky xl:top-4 xl:block xl:max-h-[calc(100dvh-2rem)] xl:self-start xl:overflow-auto">
        <ul className="grid grid-cols-1 gap-0.5 text-xs">
          {ops.map((o) => (
            <li key={`${o.method} ${o.path}`}>
              <a className="flex gap-2 rounded px-1 py-0.5 hover:bg-accent" href={`#${operationAnchor(o.method, o.path)}`}>
                <span className="w-9 shrink-0 font-mono uppercase text-muted-foreground">{o.method}</span>
                <span className="truncate font-mono">{o.path}</span>
              </a>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  );
}

/** The API's descriptions use `backticks` for code: render those as code, the rest as text. */
function Inline({ text }: { text: string | undefined }) {
  if (!text) return null;
  return (
    <>
      {text.split(/(`[^`]+`)/).map((part, i) =>
        part.startsWith("`") && part.endsWith("`") && part.length > 2 ? (
          <code key={i} className="rounded bg-muted px-1 font-mono text-[0.9em]">{part.slice(1, -1)}</code>
        ) : (
          part
        ),
      )}
    </>
  );
}

function operations(doc: OpenApi) {
  const out: { method: string; path: string; op: Operation }[] = [];
  for (const [path, item] of Object.entries(doc.paths)) {
    for (const method of ["get", "post", "put", "patch", "delete"] as const) {
      const op = item[method];
      if (op) out.push({ method, path, op });
    }
  }
  return out;
}

function pathPattern(template: string): RegExp {
  const escaped = template.replace(/[.*+?^${}()|[\]\\]/g, (c) => (c === "{" || c === "}" ? c : `\\${c}`));
  return new RegExp(`^${escaped.replace(/\{[^}]+\}/g, "[^/]+")}$`);
}

function resolve(doc: OpenApi, schema: Schema | undefined): Schema | undefined {
  let s = schema;
  for (let i = 0; s?.$ref && i < 10; i++) s = doc.components?.schemas?.[s.$ref.split("/").pop() ?? ""];
  return s;
}

function refName(schema: Schema | undefined): string | null {
  return schema?.$ref ? (schema.$ref.split("/").pop() ?? null) : null;
}

/** "string", "integer ≥ 0", "RateCard", "string[]", "Price | null", "one of: a, b". */
function typeLabel(doc: OpenApi, schema: Schema | undefined): string {
  if (!schema) return "any";
  const ref = refName(schema);
  if (ref) return ref;
  if (schema.enum) return `one of: ${schema.enum.join(", ")}`;
  if (schema.const !== undefined) return JSON.stringify(schema.const);
  const variants = schema.anyOf ?? schema.oneOf;
  if (variants) {
    const parts = variants.filter((v) => v.type !== "null").map((v) => typeLabel(doc, v));
    const nullable = variants.some((v) => v.type === "null");
    return `${parts.join(" | ")}${nullable ? " | null" : ""}`;
  }
  if (schema.type === "array") return `${typeLabel(doc, schema.items)}[]`;
  if (schema.type === "object" && schema.additionalProperties && typeof schema.additionalProperties === "object") {
    return `map of ${typeLabel(doc, schema.additionalProperties)}`;
  }
  const fmt = schema.format ? ` (${schema.format})` : "";
  const min = schema.minimum !== undefined ? ` ≥ ${schema.minimum}` : "";
  const max = schema.maximum !== undefined ? ` ≤ ${schema.maximum}` : "";
  return `${Array.isArray(schema.type) ? schema.type.join(" | ") : (schema.type ?? "any")}${fmt}${min}${max}`;
}

function SchemaView({ doc, schema, depth = 0 }: { doc: OpenApi; schema: Schema | undefined; depth?: number }) {
  const s = resolve(doc, schema);
  if (!s?.properties) return null;
  const required = new Set(s.required ?? []);
  return (
    <table className="mt-2 block w-full overflow-x-auto text-sm">
      <tbody>
        {Object.entries(s.properties).map(([name, prop]) => {
          const inner = resolve(doc, prop.type === "array" ? prop.items : (prop.anyOf?.find((v) => v.$ref) ?? prop));
          const nested = depth < 2 && inner?.properties && refName(prop.type === "array" ? prop.items : (prop.anyOf?.find((v) => v.$ref) ?? prop));
          return (
            <tr key={name} className="border-t align-top">
              <td className="py-1.5 pr-3 font-mono text-xs whitespace-nowrap">
                {name}
                {required.has(name) && <span className="text-destructive" title="required">*</span>}
              </td>
              <td className="py-1.5 pr-3 font-mono text-xs text-muted-foreground">{typeLabel(doc, prop)}</td>
              <td className="py-1.5 text-xs">
                <Inline text={prop.description ?? resolve(doc, prop)?.description} />
                {prop.default !== undefined && prop.default !== null && (
                  <span className="text-muted-foreground"> Default: <code>{JSON.stringify(prop.default)}</code>.</span>
                )}
                {nested && (
                  <details className="mt-1">
                    <summary className="cursor-pointer text-muted-foreground">{nested} fields</summary>
                    <SchemaView doc={doc} schema={inner} depth={depth + 1} />
                  </details>
                )}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

const METHOD_STYLE: Record<string, string> = {
  get: "bg-emerald-600 text-white",
  post: "bg-[var(--primary)] text-white",
};

function OperationView({ doc, method, path, op }: { doc: OpenApi; method: string; path: string; op: Operation }) {
  const params = (op.parameters ?? []) as Parameter[];
  const bodySchema = op.requestBody?.content?.["application/json"]?.schema;
  return (
    <article id={operationAnchor(method, path)} className="scroll-mt-4 rounded-xl border p-4">
      <div className="flex flex-wrap items-center gap-2">
        <span className={cn("rounded px-1.5 py-0.5 font-mono text-xs font-semibold uppercase", METHOD_STYLE[method] ?? "bg-muted")}>{method}</span>
        <code className="min-w-0 font-mono text-sm font-medium break-all">{path}</code>
      </div>
      <h3 className="mt-2 font-medium">{op.summary}</h3>
      {op.description && <p className="mt-1 text-sm text-muted-foreground"><Inline text={op.description} /></p>}
      {params.length > 0 && (
        <>
          <h4 className="mt-4 text-xs font-semibold tracking-wide text-muted-foreground uppercase">Parameters</h4>
          <table className="mt-1 block w-full overflow-x-auto text-sm">
            <tbody>
              {params.map((p) => (
                <tr key={`${p.in}-${p.name}`} className="border-t align-top">
                  <td className="py-1.5 pr-3 font-mono text-xs whitespace-nowrap">
                    {p.name}
                    {p.required && <span className="text-destructive" title="required">*</span>}
                  </td>
                  <td className="py-1.5 pr-3 text-xs text-muted-foreground">{p.in}</td>
                  <td className="py-1.5 pr-3 font-mono text-xs text-muted-foreground">{typeLabel(doc, p.schema)}</td>
                  <td className="py-1.5 text-xs">
                    <Inline text={p.description ?? p.schema?.description} />
                    {p.schema?.default !== undefined && p.schema.default !== null && (
                      <span className="text-muted-foreground"> Default: <code>{JSON.stringify(p.schema.default)}</code>.</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
      {bodySchema && (
        <>
          <h4 className="mt-4 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
            Request body <span className="font-mono normal-case">{refName(bodySchema)}</span>
          </h4>
          <SchemaView doc={doc} schema={bodySchema} />
        </>
      )}
      <h4 className="mt-4 text-xs font-semibold tracking-wide text-muted-foreground uppercase">Responses</h4>
      <ul className="mt-1 grid gap-0.5 text-sm">
        {Object.entries(op.responses ?? {}).map(([status, r]) => {
          const schema = r.content?.["application/json"]?.schema ?? r.content?.["application/problem+json"]?.schema;
          const name = refName(schema);
          return (
            <li key={status} className="flex flex-wrap gap-2">
              <Badge variant={status.startsWith("2") ? "secondary" : "outline"}>{status}</Badge>
              <span className="text-muted-foreground">{r.description}</span>
              {name && (
                <a className="font-mono text-xs text-primary hover:underline" href={`#schema-${name}`}>{name}</a>
              )}
            </li>
          );
        })}
      </ul>
      <TryIt method={method} path={path} params={params} hasBody={!!bodySchema} doc={doc} bodySchema={bodySchema} />
    </article>
  );
}

const LANGS: SnippetLanguage[] = ["curl", "python", "typescript"];

/** Fill in the parameters (and body), send the call from this page, and see it as code and its response. */
function TryIt({ method, path, params, hasBody, doc, bodySchema }: {
  method: string; path: string; params: Parameter[]; hasBody: boolean; doc: OpenApi; bodySchema: Schema | undefined;
}) {
  const [values, setValues] = useState<Record<string, string>>({});
  const [body, setBody] = useState(() => (hasBody ? JSON.stringify(exampleBody(doc, bodySchema), null, 2) : ""));
  const [result, setResult] = useState<{ data?: unknown; error?: unknown } | null>(null);
  const [running, setRunning] = useState(false);

  const request = ((): ApiRequest | { error: string } => {
    let concrete = path;
    const query: Record<string, string> = {};
    for (const p of params) {
      const v = values[p.name] ?? "";
      if (p.in === "path") {
        if (!v) return { error: `Fill in ${p.name}.` };
        concrete = concrete.replace(`{${p.name}}`, encodeURIComponent(v));
      } else if (p.in === "query" && v) query[p.name] = v;
    }
    let parsed: unknown;
    if (hasBody) {
      try {
        parsed = JSON.parse(body);
      } catch {
        return { error: "The body isn't valid JSON." };
      }
    }
    return { method: method.toUpperCase() as "GET" | "POST", path: concrete, query, body: parsed };
  })();

  async function run(e: FormEvent) {
    e.preventDefault();
    if ("error" in request) return;
    setRunning(true);
    try {
      setResult({ data: await send(request) });
    } catch (error) {
      setResult({ error });
    } finally {
      setRunning(false);
    }
  }

  return (
    <details className="mt-4 rounded-lg border bg-muted/30">
      <summary className="cursor-pointer px-3 py-2 text-sm text-muted-foreground hover:text-foreground">Try it</summary>
      <form className="grid grid-cols-1 gap-3 border-t p-3" onSubmit={run}>
        {params.length > 0 && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
            {params.map((p) => (
              <label key={`${p.in}-${p.name}`} className="grid grid-cols-1 gap-1 text-xs font-medium text-muted-foreground">
                <span>
                  <code>{p.name}</code> ({p.in}){p.required ? " *" : ""}
                </span>
                <input
                  className="h-8 rounded-md border bg-background px-2 font-mono text-xs text-foreground"
                  value={values[p.name] ?? ""}
                  placeholder={p.schema?.default != null ? String(p.schema.default) : p.schema?.enum?.join(" | ") ?? ""}
                  onChange={(e) => setValues({ ...values, [p.name]: e.target.value })}
                />
              </label>
            ))}
          </div>
        )}
        {hasBody && (
          <label className="grid grid-cols-1 gap-1 text-xs font-medium text-muted-foreground">
            Body (JSON)
            <textarea className="min-h-40 rounded-md border bg-background p-2 font-mono text-xs text-foreground" value={body} onChange={(e) => setBody(e.target.value)} spellCheck={false} />
          </label>
        )}
        {"error" in request ? (
          <p className="text-xs text-muted-foreground">{request.error}</p>
        ) : (
          <Tabs defaultValue="curl">
            <TabsList>
              {LANGS.map((l) => <TabsTrigger key={l} value={l}>{l === "curl" ? "curl" : l === "python" ? "Python" : "TypeScript"}</TabsTrigger>)}
            </TabsList>
            {LANGS.map((l) => (
              <TabsContent key={l} value={l} className="mt-2">
                <CodeBlock code={snippet(request, l)} />
              </TabsContent>
            ))}
          </Tabs>
        )}
        <div>
          <Button type="submit" size="sm" disabled={running || "error" in request}>
            <PlayIcon aria-hidden="true" /> {running ? "Sending…" : "Send"}
          </Button>
        </div>
        {result?.error !== undefined && <ErrorNotice error={result.error} title="The call failed" />}
        {result?.data !== undefined && <CodeBlock code={JSON.stringify(result.data, null, 2).slice(0, 20_000)} />}
      </form>
    </details>
  );
}

/** A starting body from the schema: its example if it has one, else required fields with placeholder values. */
function exampleBody(doc: OpenApi, schema: Schema | undefined, depth = 0): unknown {
  const s = resolve(doc, schema);
  if (!s || depth > 4) return null;
  if (s.examples?.length) return s.examples[0];
  if (s.example !== undefined) return s.example;
  if (s.type === "array") return [exampleBody(doc, s.items, depth + 1)];
  if (s.properties) {
    const out: Record<string, unknown> = {};
    for (const [k, p] of Object.entries(s.properties)) {
      if (!(s.required ?? []).includes(k) && !(p.examples?.length || p.example !== undefined)) continue;
      out[k] = p.examples?.[0] ?? p.example ?? exampleBody(doc, p, depth + 1);
    }
    return out;
  }
  if (s.type === "string") return "";
  if (s.type === "integer" || s.type === "number") return 0;
  if (s.type === "boolean") return false;
  return null;
}
