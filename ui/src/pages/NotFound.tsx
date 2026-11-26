import { Link } from "react-router";

import { PageHeader } from "@/components/PageHeader";

export function NotFound() {
  return (
    <div>
      <PageHeader title="Page not found" description="There's no page at this address." />
      <p className="text-sm">
        Try the <Link className="text-primary hover:underline" to="/rates">rates</Link> or the{" "}
        <Link className="text-primary hover:underline" to="/learn">docs</Link>.
      </p>
    </div>
  );
}
