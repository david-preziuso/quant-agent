import type { ResearchRunCounts } from "@/lib/types";
import Link from "next/link";

interface RunSummaryProps {
  runId: string;
  counts: ResearchRunCounts;
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <div className="space-y-0.5">
      <div className="font-mono text-lg text-ink-100">{value}</div>
      <div className="text-[11px] uppercase tracking-wider text-ink-500">{label}</div>
    </div>
  );
}

export function RunSummary({ runId, counts }: RunSummaryProps) {
  return (
    <section className="space-y-4 border-t border-ink-800 pt-6">
      <div className="flex items-baseline justify-between gap-4">
        <div>
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Run Summary
          </h2>
          <p className="mt-1 max-w-2xl text-xs text-ink-500">
            Operational pipeline statistics for this autonomous research cycle — not
            research conclusions.
          </p>
        </div>
        <Link
          href={`/runs/${runId}`}
          className="text-xs text-accent hover:underline"
        >
          Full pipeline detail
        </Link>
      </div>
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
        <Stat label="Assets scanned" value={counts.assets_analyzed} />
        <Stat label="Raw anomalies" value={counts.anomalies_detected} />
        <Stat label="Opportunities" value={counts.opportunities_identified} />
        <Stat label="Hypotheses generated" value={counts.hypotheses_generated} />
        <Stat
          label="Advanced to backtesting"
          value={counts.hypotheses_advanced_to_backtesting}
        />
        <Stat label="Backtests completed" value={counts.strategies_backtested} />
        <Stat label="Promising" value={counts.promising} />
        <Stat label="Needs more research" value={counts.needs_more_research} />
        <Stat label="Rejected" value={counts.rejected} />
        <Stat label="Insufficient evidence" value={counts.insufficient_evidence} />
        <Stat label="Invalid hypotheses" value={counts.invalid_hypotheses} />
        <Stat label="Duplicates skipped" value={counts.duplicates_skipped} />
      </div>
    </section>
  );
}
