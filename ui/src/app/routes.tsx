import type { RouteObject } from "react-router";

import { LazyReference } from "@/features/learn/LazyReference";
import { LearnLayout } from "@/features/learn/LearnLayout";
import { LEARN_PAGES } from "@/features/learn/pages";
import { ChangesPage } from "@/pages/Changes";
import { EstimatePage } from "@/pages/Estimate";
import { NotFound } from "@/pages/NotFound";
import { Overview } from "@/pages/Overview";
import { RatesPage } from "@/pages/Rates";
import { RouteError } from "@/pages/RouteError";
import { SourcesPage } from "@/pages/Sources";

import { Layout } from "./Layout";
import { LazyComparePage, LazyModelPage } from "./LazyPages";

// The UI server answers every one of these paths with index.html (src/weathertop/ui.py); the router picks the page.
export const routes: RouteObject[] = [
  {
    element: <Layout />,
    children: [
      {
        errorElement: <RouteError />,
        children: [
          { path: "/", element: <Overview /> },
          { path: "/rates", element: <RatesPage /> },
          { path: "/providers/:provider/models/:model", element: <LazyModelPage /> },
          { path: "/compare", element: <LazyComparePage /> },
          { path: "/changes", element: <ChangesPage /> },
          { path: "/estimate", element: <EstimatePage /> },
          { path: "/sources", element: <SourcesPage /> },
          {
            path: "/learn",
            element: <LearnLayout />,
            children: [
              ...LEARN_PAGES.map((p) => (p.slug ? { path: p.slug, element: <p.Page /> } : { index: true, element: <p.Page /> })),
              { path: "reference", element: <LazyReference /> },
            ],
          },
          { path: "*", element: <NotFound /> },
        ],
      },
    ],
  },
];
