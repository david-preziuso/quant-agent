import Link from "next/link";
import type { ResearchRunCounts } from "@/lib/types";

/** Pipeline progress stages (bars OK). */
export const FUNNEL_PROGRESS_STAGES: {
  key: keyof ResearchRunCounts;
  label: string;
  href: (runId: string) => string;
}[] = [
  {
    key: "assets_analyzed",
    label: "Assets",
    href: (id) => `/runs/${id}?tab=overview`,
  },
  {
    key: "anomalies_detected",
    label: "Anomalies",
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
    key: "memory_matches",
    label: "Memory Matches",
    href: (id) => `/runs/${id}?tab=hypotheses`,
  },
  {
    key: "followups_generated",
    label: "Follow-ups Generated",
    href: (id) => `/runs/${id}?tab=overview`,
  },
  {
    key: "followups_executed",
    label: "Follow-ups Executed",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=ADVANCED_TO_BACKTESTING`,
  },
  {
    key: "strategies_backtested",
    label: "Backtested",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=ADVANCED_TO_BACKTESTING`,
  },
];

/** Final classifications — counts only, no progress bars. */
export const FUNNEL_OUTCOME_STAGES: {
  key: keyof ResearchRunCounts;
  label: string;
  href: (runId: string) => string;
}[] = [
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
  {
    key: "insufficient_evidence",
    label: "Insufficient Evidence",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=INSUFFICIENT_EVIDENCE`,
  },
];

/** Stopped before backtesting — counts only, no progress bars. */
export const FUNNEL_STOPPED_STAGES: {
  key: keyof ResearchRunCounts;
  label: string;
  href: (runId: string) => string;
}[] = [
  {
    key: "duplicates_skipped",
    label: "Skipped Duplicates",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=SKIPPED_DUPLICATE`,
  },
  {
    key: "invalid_hypotheses",
    label: "Invalid Hypotheses",
    href: (id) => `/runs/${id}?tab=hypotheses&outcome=INVALID_HYPOTHESIS`,
  },
];

/** @deprecated Prefer FUNNEL_PROGRESS_STAGES + outcome/stopped blocks. */
export const FUNNEL_STAGES = [
  ...FUNNEL_PROGRESS_STAGES,
  ...FUNNEL_OUTCOME_STAGES,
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

function CountLink({
  label,
  value,
  href,
  showBar,
  max,
  index,
}: {
  label: string;
  value: number;
  href: string;
  showBar?: boolean;
  max?: number;
  index?: number;
}) {
  const widthPct =
    showBar && max
      ? Math.max(8, Math.round((value / max) * 100))
      : undefined;

  return (
    <li className="relative">
      <Link
        href={href}
        className="group flex items-center gap-3 rounded-sm py-1 transition-colors hover:bg-ink-800/40"
      >
        {typeof index === "number" ? (
          <span className="w-5 shrink-0 text-center font-mono text-[10px] text-ink-500">
            {index + 1}
          </span>
        ) : (
          <span className="w-5 shrink-0" />
        )}
        <div className="min-w-0 flex-1">
          <div className="mb-1 flex items-baseline justify-between gap-2">
            <span className="text-xs uppercase tracking-wider text-ink-400 group-hover:text-ink-200">
              {label}
            </span>
            <span className="font-mono text-sm font-semibold text-ink-100 group-hover:text-accent">
              {value}
            </span>
          </div>
          {showBar && widthPct != null ? (
            <div className="h-1.5 overflow-hidden rounded-sm bg-ink-800">
              <div
                className="h-full rounded-sm bg-accent/70 transition-all group-hover:bg-accent"
                style={{ width: `${widthPct}%` }}
              />
            </div>
          ) : null}
        </div>
      </Link>
    </li>
  );
}

export function ResearchFunnel({ runId, counts, compact = false }: ResearchFunnelProps) {
  const max = Math.max(
    1,
    ...FUNNEL_PROGRESS_STAGES.map((s) => countValue(counts, s.key)),
  );

  const hasStoppedCounts =
    countValue(counts, "duplicates_skipped") > 0 ||
    countValue(counts, "invalid_hypotheses") > 0;

  const gap = compact ? "gap-1.5" : "gap-2";

  return (
    <div
      className={`flex flex-col ${compact ? "gap-4" : "gap-6"}`}
      aria-label="Research funnel"
    >
      <ol className={`flex flex-col ${gap}`}>
        {FUNNEL_PROGRESS_STAGES.map((stage, i) => (
          <CountLink
            key={stage.key}
            label={stage.label}
            value={countValue(counts, stage.key)}
            href={stage.href(runId)}
            showBar
            max={max}
            index={i}
          />
        ))}
      </ol>

      <div className="space-y-2">
        <h3 className="text-[11px] font-medium uppercase tracking-wider text-ink-500">
          Final research outcomes
        </h3>
        <ul className={`flex flex-col ${gap}`}>
          {FUNNEL_OUTCOME_STAGES.map((stage) => (
            <CountLink
              key={stage.key}
              label={stage.label}
              value={countValue(counts, stage.key)}
              href={stage.href(runId)}
            />
          ))}
        </ul>
      </div>

      {(hasStoppedCounts || !compact) && (
        <div className="space-y-2">
          <h3 className="text-[11px] font-medium uppercase tracking-wider text-ink-500">
            Stopped before backtesting
          </h3>
          <ul className={`flex flex-col ${gap}`}>
            {FUNNEL_STOPPED_STAGES.map((stage) => (
              <CountLink
                key={stage.key}
                label={stage.label}
                value={countValue(counts, stage.key)}
                href={stage.href(runId)}
              />
            ))}
            <li>
              <Link
                href={`/runs/${runId}?tab=hypotheses&outcome=RESEARCH_PLANNING_FAILED`}
                className="group flex items-center gap-3 rounded-sm py-1 text-xs text-ink-500 transition-colors hover:bg-ink-800/40 hover:text-ink-300"
              >
                <span className="w-5 shrink-0" />
                <span className="uppercase tracking-wider">
                  Planning / backtest failures
                </span>
                <span className="ml-auto font-mono text-[10px] text-ink-600 group-hover:text-ink-400">
                  filter
                </span>
              </Link>
            </li>
            <li>
              <Link
                href={`/runs/${runId}?tab=hypotheses&outcome=BACKTEST_FAILED`}
                className="group flex items-center gap-3 rounded-sm py-1 text-xs text-ink-500 transition-colors hover:bg-ink-800/40 hover:text-ink-300"
              >
                <span className="w-5 shrink-0" />
                <span className="uppercase tracking-wider">Backtest failed</span>
                <span className="ml-auto font-mono text-[10px] text-ink-600 group-hover:text-ink-400">
                  filter
                </span>
              </Link>
            </li>
          </ul>
        </div>
      )}
    </div>
  );
}
