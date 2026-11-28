import { NavLink, Outlet } from "react-router";

import { cn } from "@/lib/utils";

import { LEARN_PAGES } from "./pages";

const link = ({ isActive }: { isActive: boolean }) =>
  cn("block rounded-md px-2 py-1 text-sm text-muted-foreground hover:bg-accent hover:text-foreground", isActive && "bg-accent font-medium text-foreground");

export function LearnLayout() {
  return (
    <div className="grid grid-cols-1 gap-8 md:grid-cols-[12rem_minmax(0,1fr)]">
      <nav aria-label="Docs" className="md:sticky md:top-4 md:self-start">
        <ul className="grid grid-cols-1 gap-0.5">
          {LEARN_PAGES.map((p) => (
            <li key={p.slug}>
              <NavLink to={p.slug ? `/learn/${p.slug}` : "/learn"} end className={link}>{p.title}</NavLink>
            </li>
          ))}
          <li className="mt-2 border-t pt-2">
            <NavLink to="/learn/reference" className={link}>API reference</NavLink>
          </li>
        </ul>
      </nav>
      <div className="min-w-0">
        <Outlet />
      </div>
    </div>
  );
}
