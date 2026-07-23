import Link from "next/link";
import type { MarketObservation } from "@/lib/types";

interface MarketObservationsProps {
  observations: MarketObservation[];
  runId: string;
}

export function MarketObservations({ observations, runId }: MarketObservationsProps) {
  if (observations.length === 0) return null;

  return (
    <section className="space-y-3">
      <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
        Today&apos;s Market Observations
      </h2>
      <ul className="space-y-3">
        {observations.map((obs) => (
          <li key={obs.opportunity_id} className="space-y-1">
            <p className="text-sm leading-relaxed text-ink-200">{obs.statement}</p>
            <div className="flex flex-wrap gap-3 text-[11px] text-ink-500">
              <span className="font-mono text-accent">{obs.symbol}</span>
              <span className="font-mono">
                Research Opportunity Score {obs.research_opportunity_score}/100
              </span>
              <Link
                href={`/runs/${runId}?tab=opportunities`}
                className="text-accent hover:underline"
              >
                View opportunity
              </Link>
            </div>
          </li>
        ))}
      </ul>
    </section>
  );
}
