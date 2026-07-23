import Link from "next/link";
import type { Hypothesis } from "@/lib/types";
import { formatPct } from "@/lib/format";

interface HypothesisCardProps {
  hypothesis: Hypothesis;
  compact?: boolean;
}

export function HypothesisCard({ hypothesis, compact = false }: HypothesisCardProps) {
  return (
    <article className="border-b border-ink-700 py-4 last:border-b-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <Link
          href={`/hypotheses/${hypothesis.hypothesis_id}`}
          className="text-base font-medium text-ink-100 hover:text-accent"
        >
          {hypothesis.title}
        </Link>
        <div className="flex items-center gap-3 font-mono text-xs text-ink-400">
          <span>{hypothesis.hypothesis_type}</span>
          <span className="text-accent">{formatPct(hypothesis.confidence)}</span>
        </div>
      </div>
      <p className="mt-2 text-sm leading-relaxed text-ink-300">
        {hypothesis.hypothesis_statement}
      </p>
      {!compact ? (
        <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-400">
          <span>
            Universe:{" "}
            <span className="font-mono text-ink-300">
              {hypothesis.asset_universe.join(", ")}
            </span>
          </span>
          <span>
            Hold:{" "}
            <span className="font-mono text-ink-300">
              {hypothesis.holding_period}d
            </span>
          </span>
          <span>
            Bench:{" "}
            <span className="font-mono text-ink-300">{hypothesis.benchmark}</span>
          </span>
        </div>
      ) : null}
    </article>
  );
}
