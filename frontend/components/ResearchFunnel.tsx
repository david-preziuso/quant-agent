import Link from "next/link";
import type { ResearchRunCounts } from "@/lib/types";

export const FUNNEL_STAGES: {
  key: keyof ResearchRunCounts;
  label: string;
  href: (runId: string) => string;
}[] = [
  {
    key: "assets_analyzed",
    label: "Assets Scanned",
    href: (id) => `/runs/${id}?tab=overview`,
  },
  {
    key: "anomalies_detected",
    label: "Raw Anomalies",
    href: (id) => `/runs/${id}?tab=anomalies`,
  },
  {
    key: "opportunities_identified",
    label: "Opportunities",
    href: (id) => `/runs/${id}?tab=opportunities`,
  },
  {
    key: "hypotheses_generated",
    label: "Hypotheses Generated",
    href: (id) => `/runs/${id}?tab=hypotheses`,
  },
  {
    key: "hypotheses_advanced_to_backtesting",
    label: "Advanced to Backtesting",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=ADVANCED_TO_BACKTESTING`,
  },
  {
    key: "strategies_backtested",
    label: "Backtests Completed",
    href: (id) => `/runs/${id}?tab=hypotheses`,
  },
  {
    key: "promising",
    label: "Promising",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=PROMISING`,
  },
  {
    key: "needs_more_research",
    label: "Needs More Research",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=NEEDS_MORE_RESEARCH`,
  },
  {
    key: "rejected",
    label: "Rejected",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=REJECTED`,
  },
];

interface ResearchFunnelProps {
  runId: string;
  counts: ResearchRunCounts;
  compact?: boolean;
}

function countValue(counts: ResearchRunCounts, key: keyof ResearchRunCounts): number {
  const v = counts[key];
  return typeof v === "number" ? v : 0;
}

export function ResearchFunnel({ runId, counts, compact = false }: ResearchFunnelProps) {
  const max = Math.max(1, ...FUNNEL_STAGES.map((s) => countValue(counts, s.key)));

  return (
    <ol
      className={`flex flex-col ${compact ? "gap-1.5" : "gap-2"}`}
      aria-label="Research funnel"
    >
      {FUNNEL_STAGES.map((stage, i) => {
        const value = countValue(counts, stage.key);
        const widthPct = Math.max(8, Math.round((value / max) * 100));
        return (
          <li key={stage.key} className="relative">
            <Link
              href={stage.href(runId)}
              className="group flex items-center gap-3 rounded-sm py-1 transition-colors hover:bg-ink-800/40"
            >
              <span className="w-5 shrink-0 text-center font-mono text-[10px] text-ink-500">
                {i + 1}
              </span>
              <div className="min-w-0 flex-1">
                <div className="mb-1 flex items-baseline justify-between gap-2">
                  <span className="text-xs uppercase tracking-wider text-ink-400 group-hover:text-ink-200">
                    {stage.label}
                  </span>
                  <span className="font-mono text-sm font-semibold text-ink-100 group-hover:text-accent">
                    {value}
                  </span>
                </div>
                <div className="h-1.5 overflow-hidden rounded-sm bg-ink-800">
                  <div
                    className="h-full rounded-sm bg-accent/70 transition-all group-hover:bg-accent"
                    style={{ width: `${widthPct}%` }}
                  />
                </div>
              </div>
            </Link>
          </li>
        );
      })}
    </ol>
  );
}
