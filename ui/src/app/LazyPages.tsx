import { lazy, Suspense } from "react";

import { Loading } from "@/components/Loading";

// The pages with charts load Recharts; as chunks of their own, the first page doesn't wait for it.
const Model = lazy(() => import("@/pages/Model").then((m) => ({ default: m.ModelPage })));
const Compare = lazy(() => import("@/pages/Compare").then((m) => ({ default: m.ComparePage })));

export function LazyModelPage() {
  return (
    <Suspense fallback={<Loading rows={10} />}>
      <Model />
    </Suspense>
  );
}

export function LazyComparePage() {
  return (
    <Suspense fallback={<Loading rows={6} />}>
      <Compare />
    </Suspense>
  );
}
