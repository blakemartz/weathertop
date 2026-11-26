/** The variants a workload can ask for (GET /v1/rates lists which a model has). */
export const CONTEXTS: { label: string; value: Record<string, string> | null }[] = [
  { label: "Standard", value: null },
  { label: "Batch", value: { processing: "batch" } },
  { label: "Flex", value: { service_tier: "flex" } },
  { label: "Priority", value: { service_tier: "priority" } },
  { label: "Fast mode", value: { speed: "fast" } },
  { label: "Regional endpoint", value: { region: "regional" } },
  { label: "Devin Enterprise", value: { plan: "enterprise" } },
];
