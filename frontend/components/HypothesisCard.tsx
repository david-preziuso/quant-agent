import Link from "next/link";
import { ScoreSplit } from "@/components/ScoreSplit";
import type { EvaluationResult, Hypothesis } from "@/lib/types";

interface HypothesisCardProps {
  hypothesis: Hypothesis;
  evaluation?: EvaluationResult | null;
  classification?: string | null;
  compact?: boolean;
}

export function HypothesisCard({
  hypothesis,
  evaluation,
  classification,
  compact = false,
}: HypothesisCardProps) {
  return (
    <article className="border-b border-ink-700 py-4 last:border-b-0">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <Link
          href={`/hypotheses/${hypothesis.hypothesis_id}`}
          className="text-base font-medium text-ink-100 hover:text-accent"
        >
          {hypothesis.title}
        </Link>
        <span className="font-mono text-xs text-ink-400">
          {hypothesis.hypothesis_type}
        </span>
      </div>
      <div className="mt-2">
        <ScoreSplit
          confidence={hypothesis.confidence}
          validationScore={evaluation?.validation_score}
          classification={classification ?? evaluation?.status ?? null}
          compact
        />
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
