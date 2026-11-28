import { MountainIcon } from "lucide-react";
import { useEffect } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router";

import { GitHubMark } from "@/components/GitHubMark";
import { cn } from "@/lib/utils";

const EXPLORE = [
  { to: "/rates", label: "Rates" },
  { to: "/compare", label: "Compare" },
  { to: "/changes", label: "Changes" },
  { to: "/estimate", label: "Estimate" },
  { to: "/sources", label: "Sources" },
];

/** The project's source code. */
const REPOSITORY = "https://github.com/blakemartz/weathertop";

/** The active item differs by colour only: a bolder weight would widen it and shift the items after it. */
function navClass({ isActive }: { isActive: boolean }) {
  return cn("text-sm font-medium text-muted-foreground transition-colors hover:text-foreground", isActive && "text-foreground");
}

/** The browser's light or dark preference, as shadcn's `.dark` class, kept in step when it changes. */
function useSystemTheme() {
  useEffect(() => {
    const media = globalThis.matchMedia?.("(prefers-color-scheme: dark)");
    if (!media) return;
    const apply = () => document.documentElement.classList.toggle("dark", media.matches);
    apply();
    media.addEventListener("change", apply);
    return () => media.removeEventListener("change", apply);
  }, []);
}

export function Layout() {
  useSystemTheme();
  const { pathname } = useLocation();
  // "Docs" is every page under /learn but the reference, which has its own link.
  const inDocs = pathname.startsWith("/learn") && !pathname.startsWith("/learn/reference");
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:top-2 focus:left-2 focus:rounded focus:bg-background focus:p-2">
        Skip to content
      </a>
      <header className="border-b">
        {/* The row is centred in the bar, and its items share the logo's baseline (the icon is centred on its own). */}
        <div className="mx-auto flex h-14 max-w-7xl items-center px-4">
          <div className="flex w-full items-baseline gap-6">
            <Link to="/" className="flex items-baseline gap-2 text-xl font-semibold tracking-tight">
              <MountainIcon className="size-5 self-center" strokeWidth={1.5} aria-hidden="true" />
              Weathertop
            </Link>
            <nav aria-label="Explore" className="hidden items-baseline gap-4 md:flex">
              {EXPLORE.map((item) => (
                <NavLink key={item.to} to={item.to} className={navClass}>
                  {item.label}
                </NavLink>
              ))}
            </nav>
            <nav aria-label="Learn" className="ml-auto flex items-baseline gap-4">
              <NavLink to="/learn" className={() => navClass({ isActive: inDocs })}>
                Docs
              </NavLink>
              <NavLink to="/learn/reference" className={(state) => cn(navClass(state), "hidden sm:inline")}>
                API reference
              </NavLink>
            </nav>
            <a href={REPOSITORY} className="self-center text-muted-foreground transition-colors hover:text-foreground" aria-label="Weathertop on GitHub" title="Weathertop on GitHub">
              <GitHubMark className="size-5" />
            </a>
          </div>
        </div>
        <nav aria-label="Explore" className="flex gap-4 overflow-x-auto border-t px-4 py-2 md:hidden">
          {EXPLORE.map((item) => (
            <NavLink key={item.to} to={item.to} className={navClass}>
              {item.label}
            </NavLink>
          ))}
        </nav>
      </header>
      <main id="main" className="mx-auto w-full max-w-7xl flex-1 px-4 py-8">
        <Outlet />
      </main>
      <footer className="border-t">
        <div className="mx-auto flex max-w-7xl flex-wrap gap-x-6 gap-y-1 px-4 py-4 text-xs text-muted-foreground">
          <span>List prices from each provider's own published pages. Prices in USD.</span>
          <a className="hover:text-foreground" href="/openapi.json">
            OpenAPI document
          </a>
          <Link className="hover:text-foreground" to="/sources">
            Source health
          </Link>
          <a className="hover:text-foreground" href={REPOSITORY}>
            Source code on GitHub
          </a>
        </div>
      </footer>
    </div>
  );
}
