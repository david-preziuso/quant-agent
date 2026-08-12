import Link from "next/link";
import { countValue } from "@/lib/runPipeline";
import type { ResearchRunCounts } from "@/lib/types";

interface OutcomeSummaryProps {
  runId: string;
  counts: ResearchRunCounts;
}

const OUTCOMES = [
  {
    key: "promising" as const,
    label: "Promising",
    blurb: "Strong enough to advance",
  },
  {
    key: "needs_more_research" as const,
    label: "Needs Research",
    blurb: "Interesting but unresolved",
  },
  {
    key: "insufficient_evidence" as const,
    label: "Insufficient",
    blurb: "Evidence too limited",
  },
  {
    key: "rejected" as const,
    label: "Rejected",
    blurb: "Not supported",
  },
];

export function OutcomeSummary({ runId, counts }: OutcomeSummaryProps) {
  return (
    <section aria-label="Final research outcomes">
      <h2 className="ql-section-label mb-3">Outcomes</h2>
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        {OUTCOMES.map((o) => {
          const value = countValue(counts, o.key);
          return (
            <Link
              key={o.key}
              href={`/runs/${runId}?tab=hypotheses&outcome=${o.key === "needs_more_research" ? "NEEDS_MORE_RESEARCH" : o.key === "insufficient_evidence" ? "INSUFFICIENT_EVIDENCE" : o.key.toUpperCase()}`}
              className="ql-focus ql-surface-subtle group px-3 py-3 transition-colors hover:border-ink-600 hover:bg-ink-800/40"
            >
              <div className="text-[10px] uppercase tracking-[0.14em] text-ink-500 group-hover:text-ink-400">
                {o.label}
              </div>
              <div className="mt-1 font-mono text-2xl font-medium text-ink-100 group-hover:text-accent">
                {value}
              </div>
              <p className="mt-1 text-[11px] leading-snug text-ink-500">{o.blurb}</p>
            </Link>
          );
        })}
      </div>
    </section>
  );
}
