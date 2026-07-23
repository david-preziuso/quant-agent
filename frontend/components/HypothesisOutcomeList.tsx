import Link from "next/link";
import type { HypothesisArtifact, HypothesisPipelineOutcome } from "@/lib/types";
import {
  badgeClass,
  formatPct,
  pipelineOutcomeLabel,
  pipelineOutcomeTone,
} from "@/lib/format";

interface HypothesisOutcomeListProps {
  artifacts: HypothesisArtifact[];
  outcomeFilter?: HypothesisPipelineOutcome | string | null;
}

export function HypothesisOutcomeList({
  artifacts,
  outcomeFilter,
}: HypothesisOutcomeListProps) {
  const filtered =
    outcomeFilter && outcomeFilter.length > 0
      ? artifacts.filter((a) => {
          const o = a.pipeline_outcome;
          if (!o) return false;
          // ADVANCED_TO_BACKTESTING filter also shows later pipeline outcomes
          if (outcomeFilter === "ADVANCED_TO_BACKTESTING") {
            return (
              o === "ADVANCED_TO_BACKTESTING" ||
              o === "PROMISING" ||
              o === "NEEDS_MORE_RESEARCH" ||
              o === "REJECTED" ||
              o === "BACKTEST_FAILED" ||
              o === "INSUFFICIENT_DATA"
            );
          }
          return o === outcomeFilter;
        })
      : artifacts;

  if (filtered.length === 0) {
    return (
      <p className="text-sm text-ink-400">
        {outcomeFilter
          ? `No hypotheses with outcome ${outcomeFilter}.`
          : "No hypotheses for this run."}
      </p>
    );
  }

  return (
    <ul className="divide-y divide-ink-800">
      {filtered.map((a) => {
        const h = a.hypothesis;
        return (
          <li key={h.hypothesis_id} className="py-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <Link
                href={`/hypotheses/${h.hypothesis_id}`}
                className="text-base font-medium text-ink-100 hover:text-accent"
              >
                {h.title}
              </Link>
              <div className="flex flex-wrap items-center gap-2">
                {a.pipeline_outcome ? (
                  <span
                    className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(pipelineOutcomeTone(a.pipeline_outcome))}`}
                  >
                    {pipelineOutcomeLabel(a.pipeline_outcome)}
                  </span>
                ) : (
                  <span className="font-mono text-[10px] uppercase text-ink-500">
                    pending
                  </span>
                )}
                <span className="font-mono text-xs text-accent">
                  {formatPct(h.confidence)}
                </span>
              </div>
            </div>
            <p className="mt-2 text-sm leading-relaxed text-ink-300">
              {h.hypothesis_statement}
            </p>
            {a.pipeline_reason ? (
              <p className="mt-2 text-xs text-ink-400">
                <span className="text-ink-500">Reason: </span>
                {a.pipeline_reason}
              </p>
            ) : null}
            {a.report_id ? (
              <Link
                href={`/reports/${a.report_id}`}
                className="mt-2 inline-block text-xs text-accent hover:underline"
              >
                View report
              </Link>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
