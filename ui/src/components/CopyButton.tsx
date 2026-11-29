import { CheckIcon, CopyIcon } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";

/** Copies `text` to the clipboard and says so for two seconds. `caption` replaces the button's "Copy". */
export function CopyButton({ text, label = "Copy", caption = "Copy", variant = "outline" }: {
  text: string; label?: string; caption?: string; variant?: "outline" | "default";
}) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");

  useEffect(() => {
    if (state === "idle") return;
    const reset = setTimeout(() => setState("idle"), 2000);
    return () => clearTimeout(reset);
  }, [state]);

  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      // No clipboard access (an insecure context, or permission refused): the text is on screen to select.
      setState("failed");
    }
  }

  return (
    <Button type="button" variant={variant} size="sm" onClick={copy} aria-label={label}>
      {state === "copied" ? <CheckIcon aria-hidden="true" /> : <CopyIcon aria-hidden="true" />}
      <span aria-live="polite">{state === "copied" ? "Copied" : state === "failed" ? "Select and copy" : caption}</span>
    </Button>
  );
}
