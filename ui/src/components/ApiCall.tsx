import { BookOpenIcon, CodeIcon } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router";

import { requestPath, type ApiRequest } from "@/api/client";
import { snippet, type SnippetLanguage } from "@/api/snippets";
import { CopyButton } from "@/components/CopyButton";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

const LANGUAGES: { id: SnippetLanguage; label: string }[] = [
  { id: "curl", label: "curl" },
  { id: "python", label: "Python" },
  { id: "typescript", label: "TypeScript" },
];

const MAX_RESPONSE_CHARS = 20_000;

/**
 * "Show the API call" (docs/ui.md): the request behind a view, exactly as the page sent it, as code to paste,
 * with the response it got. Every dashboard has one, so the dashboards teach the API.
 */
export function ApiCall({ request, response, label = "Show the API call" }: {
  request: ApiRequest;
  response?: unknown;
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const responseText = useMemo(() => {
    if (!open || response === undefined) return "";
    const text = JSON.stringify(response, null, 2);
    return text.length > MAX_RESPONSE_CHARS ? `${text.slice(0, MAX_RESPONSE_CHARS)}\n… (${text.length.toLocaleString()} characters in all)` : text;
  }, [open, response]);

  return (
    <details className="group min-w-0 rounded-lg border bg-muted/30 text-sm" onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 text-muted-foreground hover:text-foreground">
        <CodeIcon className="size-4" aria-hidden="true" />
        <span className="shrink-0 whitespace-nowrap">{label}</span>
        <code className="ml-1 min-w-0 truncate font-mono text-xs">
          {request.method} {requestPath(request)}
        </code>
      </summary>
      {open && (
        <div className="border-t px-3 py-3">
          <Tabs defaultValue="curl">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <TabsList className="max-w-full flex-wrap justify-start group-data-[orientation=horizontal]/tabs:h-auto">
                {LANGUAGES.map((l) => (
                  <TabsTrigger key={l.id} value={l.id}>
                    {l.label}
                  </TabsTrigger>
                ))}
                {response !== undefined && <TabsTrigger value="response">Response</TabsTrigger>}
              </TabsList>
              <Link to={`/learn/reference#${encodeURIComponent(`${request.method} ${request.path}`)}`} className="inline-flex items-center gap-1 text-xs text-primary hover:underline">
                <BookOpenIcon className="size-3.5" aria-hidden="true" />
                {request.path} in the API reference
              </Link>
            </div>
            {LANGUAGES.map((l) => {
              const code = snippet(request, l.id);
              return (
                <TabsContent key={l.id} value={l.id} className="mt-2">
                  <CodeBlock code={code} />
                </TabsContent>
              );
            })}
            {response !== undefined && (
              <TabsContent value="response" className="mt-2">
                <CodeBlock code={responseText} />
              </TabsContent>
            )}
          </Tabs>
        </div>
      )}
    </details>
  );
}

/** Code with a copy button. Long lines scroll inside the block: `w-0 min-w-full` keeps a long line from widening
 * whatever holds it (a pre's width otherwise counts towards its ancestors' intrinsic sizes). */
export function CodeBlock({ code }: { code: string }) {
  return (
    <div className="relative min-w-0">
      <pre className="max-h-96 w-0 min-w-full overflow-auto rounded-md border bg-background p-3 pr-24 font-mono text-xs leading-relaxed">
        <code>{code}</code>
      </pre>
      <div className="absolute top-2 right-2">
        <CopyButton text={code} />
      </div>
    </div>
  );
}
