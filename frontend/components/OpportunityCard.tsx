import Link from "next/link";
import type { ResearchOpportunity } from "@/lib/types";
import { anomalyTypeLabel, badgeClass, priorityTone } from "@/lib/format";

interface OpportunityCardProps {
  opportunity: ResearchOpportunity;
  compact?: boolean;
}

export function OpportunityCard({ opportunity, compact = false }: OpportunityCardProps) {
  return (
    <article className="border-b border-ink-700 py-4 last:border-b-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-mono text-base font-medium text-accent">
            {opportunity.symbol}
          </span>
          <span
            className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(priorityTone(opportunity.priority))}`}
          >
            {opportunity.priority}
          </span>
        </div>
        <span className="font-mono text-sm text-ink-100">
          score {opportunity.opportunity_score}
        </span>
      </div>

      <p className="mt-2 text-sm leading-relaxed text-ink-300">{opportunity.summary}</p>

      {!compact && opportunity.signal_highlights.length > 0 ? (
        <ul className="mt-3 space-y-1">
          {opportunity.signal_highlights.map((h) => (
            <li key={h} className="text-xs text-ink-400 before:mr-2 before:text-accent before:content-['›']">
              {h}
            </li>
          ))}
        </ul>
      ) : null}

      {!compact ? (
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-500">
          {opportunity.as_of ? (
            <span className="font-mono">as of {opportunity.as_of}</span>
          ) : null}
          {opportunity.source_anomaly_types.length > 0 ? (
            <span>
              {opportunity.source_anomaly_types.map(anomalyTypeLabel).join(" · ")}
            </span>
          ) : null}
          {opportunity.anomaly_ids.length > 0 ? (
            <span className="font-mono">
              {opportunity.anomaly_ids.length} anomal
              {opportunity.anomaly_ids.length === 1 ? "y" : "ies"}
            </span>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

interface OpportunityTableProps {
  opportunities: ResearchOpportunity[];
  runId?: string;
}

export function OpportunityTable({ opportunities, runId }: OpportunityTableProps) {
  if (opportunities.length === 0) {
    return (
      <p className="text-sm text-ink-400">No opportunities identified for this run.</p>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] border-collapse text-left text-sm">
        <thead>
          <tr className="border-b border-ink-700 text-xs uppercase tracking-wider text-ink-400">
            <th className="py-2 pr-3 font-medium">Symbol</th>
            <th className="py-2 pr-3 font-medium">Score</th>
            <th className="py-2 pr-3 font-medium">Priority</th>
            <th className="py-2 pr-3 font-medium">Signals</th>
            <th className="py-2 font-medium">Summary</th>
          </tr>
        </thead>
        <tbody>
          {opportunities.map((o) => (
            <tr
              key={o.opportunity_id}
              className="border-b border-ink-800/80 align-top hover:bg-ink-800/40"
            >
              <td className="py-2.5 pr-3 font-mono text-accent">{o.symbol}</td>
              <td className="py-2.5 pr-3 font-mono text-ink-100">
                {o.opportunity_score}
              </td>
              <td className="py-2.5 pr-3">
                <span
                  className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(priorityTone(o.priority))}`}
                >
                  {o.priority}
                </span>
              </td>
              <td className="py-2.5 pr-3 text-xs text-ink-400">
                {o.signal_highlights.slice(0, 2).join(" · ") || "—"}
              </td>
              <td className="py-2.5 text-ink-300">
                {runId ? (
                  <Link
                    href={`/runs/${runId}?tab=opportunities`}
                    className="hover:text-accent"
                  >
                    {o.summary}
                  </Link>
                ) : (
                  o.summary
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
