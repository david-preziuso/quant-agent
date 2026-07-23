import Link from "next/link";
import type { ResearchRunCounts } from "@/lib/types";

const METRICS: {
  key: keyof ResearchRunCounts;
  label: string;
  href: (runId: string) => string;
}[] = [
  {
    key: "assets_analyzed",
    label: "Assets analyzed",
    href: (id) => `/runs/${id}`,
  },
  {
    key: "anomalies_detected",
    label: "Anomalies",
    href: (id) => `/runs/${id}?tab=anomalies`,
  },
  {
    key: "hypotheses_generated",
    label: "Hypotheses",
    href: (id) => `/runs/${id}?tab=hypotheses`,
  },
  {
    key: "strategies_backtested",
    label: "Backtested",
    href: (id) => `/runs/${id}?tab=hypotheses`,
  },
  {
    key: "passed_validation",
    label: "Passed validation",
    href: (id) => `/runs/${id}?tab=reports`,
  },
  {
    key: "promising",
    label: "Promising",
    href: (id) => `/runs/${id}?tab=reports`,
  },
];

interface BriefSummaryProps {
  runId: string;
  counts: ResearchRunCounts;
  headline?: string;
}

export function BriefSummary({ runId, counts, headline }: BriefSummaryProps) {
  return (
    <section className="space-y-5">
      {headline ? (
        <p className="max-w-3xl text-sm leading-relaxed text-ink-300">{headline}</p>
      ) : null}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        {METRICS.map(({ key, label, href }) => (
          <Link
            key={key}
            href={href(runId)}
            className="group border-b border-ink-700 pb-3 pt-1 transition-colors hover:border-accent/50"
          >
            <div className="font-mono text-2xl font-semibold tracking-tight text-ink-100 group-hover:text-accent">
              {counts[key]}
            </div>
            <div className="mt-1 text-xs uppercase tracking-wider text-ink-400">
              {label}
            </div>
          </Link>
        ))}
      </div>
    </section>
  );
}
