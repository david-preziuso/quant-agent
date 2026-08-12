import Link from "next/link";
import { EmptyState } from "@/components/run/EmptyState";
import { RESEARCH_OPPORTUNITY_SCORE_HELP } from "@/components/OpportunityCard";
import { anomalyTypeLabel } from "@/lib/format";
import { isRunActive } from "@/lib/runPipeline";
import type {
  BriefOpportunity,
  ResearchOpportunity,
  ResearchRunState,
} from "@/lib/types";

interface OpportunityRowProps {
  opportunity: ResearchOpportunity;
  brief?: BriefOpportunity;
  runId: string;
}

function topMetric(o: ResearchOpportunity): string | null {
  const m = o.supporting_metrics || {};
  if (m.volatility_20d != null) {
    return `${(m.volatility_20d * 100).toFixed(1)}% realized volatility`;
  }
  if (m.return_5d != null) {
    return `${(m.return_5d * 100).toFixed(1)}% 5-day return`;
  }
  if (m.volume_zscore_30d != null) {
    return `Volume z-score ${m.volume_zscore_30d.toFixed(1)}`;
  }
  const first = Object.entries(m)[0];
  if (!first) return null;
  return `${first[0].replace(/_/g, " ")} ${
    Math.abs(first[1]) < 2 ? first[1].toFixed(2) : first[1].toFixed(1)
  }`;
}

export function OpportunityRow({ opportunity, brief, runId }: OpportunityRowProps) {
  const reason =
    brief?.why_interesting ||
    opportunity.signal_highlights[0] ||
    opportunity.source_anomaly_types.map(anomalyTypeLabel).join(" · ") ||
    opportunity.summary;
  const metric = topMetric(opportunity);

  return (
    <article className="border-b border-ink-800/80 py-4 last:border-b-0">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0 space-y-1.5">
          <div className="flex flex-wrap items-baseline gap-2">
            <span className="font-mono text-base font-medium text-accent">
              {opportunity.symbol}
            </span>
            <span className="text-[10px] uppercase tracking-[0.12em] text-ink-500">
              {opportunity.priority}
            </span>
          </div>
          <p className="text-sm leading-snug text-ink-300">{reason}</p>
          <div className="flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-ink-500">
            {metric ? <span className="font-mono">{metric}</span> : null}
            {opportunity.source_anomaly_types.length > 0 ? (
              <span>
                {opportunity.source_anomaly_types.map(anomalyTypeLabel).slice(0, 2).join(" · ")}
              </span>
            ) : null}
          </div>
        </div>
        <div
          className="shrink-0 text-right"
          title={RESEARCH_OPPORTUNITY_SCORE_HELP}
        >
          <div className="font-mono text-2xl font-medium tabular-nums text-ink-100">
            {opportunity.opportunity_score}
          </div>
          <div className="text-[10px] uppercase tracking-[0.1em] text-ink-600">
            score
          </div>
        </div>
      </div>
      <Link
        href={`/runs/${runId}?tab=opportunities`}
        className="ql-focus mt-2 inline-block text-xs text-accent hover:text-accent-dim"
      >
        View opportunity →
      </Link>
    </article>
  );
}

interface TopOpportunitiesProps {
  opportunities: ResearchOpportunity[];
  briefOpportunities?: BriefOpportunity[];
  runId: string;
  state: ResearchRunState;
  limit?: number;
}

export function TopOpportunities({
  opportunities,
  briefOpportunities = [],
  runId,
  state,
  limit = 5,
}: TopOpportunitiesProps) {
  const briefById = new Map(
    briefOpportunities.map((b) => [b.opportunity.opportunity_id, b]),
  );
  const rows = opportunities.slice(0, limit);
  const active = isRunActive(state);

  return (
    <section className="space-y-2">
      <div className="flex items-baseline justify-between gap-3">
        <h2 className="ql-section-label">Top Opportunities</h2>
        {opportunities.length > limit ? (
          <Link
            href={`/runs/${runId}?tab=opportunities`}
            className="text-xs text-ink-500 hover:text-accent"
          >
            View all {opportunities.length}
          </Link>
        ) : null}
      </div>
      {rows.length === 0 ? (
        <EmptyState
          title={
            active
              ? "Waiting for opportunity ranking to complete."
              : "No qualifying research opportunities were identified."
          }
        />
      ) : (
        <div>
          {rows.map((o) => (
            <OpportunityRow
              key={o.opportunity_id}
              opportunity={o}
              brief={briefById.get(o.opportunity_id)}
              runId={runId}
            />
          ))}
        </div>
      )}
    </section>
  );
}
