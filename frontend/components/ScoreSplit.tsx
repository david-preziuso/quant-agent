import {
  aiConfidenceOutOf100,
  badgeClass,
  evaluationStatusLabel,
  pipelineOutcomeLabel,
  pipelineOutcomeTone,
  statusTone,
  validationScoreOutOf100,
} from "@/lib/format";
import type { EvaluationStatus, HypothesisPipelineOutcome } from "@/lib/types";

interface ScoreSplitProps {
  /** AI hypothesis confidence (0–1). */
  confidence: number;
  /** Empirical validation score (0–100), if evaluated. */
  validationScore?: number | null;
  /** Final classification from evaluation or pipeline. */
  classification?: EvaluationStatus | HypothesisPipelineOutcome | string | null;
  compact?: boolean;
}

const EVAL_STATUSES = new Set([
  "REJECTED",
  "NEEDS_MORE_RESEARCH",
  "PROMISING",
  "INSUFFICIENT_EVIDENCE",
]);

function classificationLabel(value: string): string {
  if (EVAL_STATUSES.has(value)) return evaluationStatusLabel(value);
  return pipelineOutcomeLabel(value);
}

function classificationTone(value: string) {
  if (EVAL_STATUSES.has(value)) return statusTone(value);
  return pipelineOutcomeTone(value);
}

export function ScoreSplit({
  confidence,
  validationScore,
  classification,
  compact = false,
}: ScoreSplitProps) {
  const ai = aiConfidenceOutOf100(confidence);
  const empirical =
    validationScore != null ? validationScoreOutOf100(validationScore) : null;

  const classTone =
    classification != null ? classificationTone(String(classification)) : null;
  const classLabel =
    classification != null ? classificationLabel(String(classification)) : null;

  if (compact) {
    return (
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-ink-400">
        <span title="AI prior belief before backtest">AI conf {ai}/100</span>
        {empirical != null ? (
          <span title="Empirical score from backtest/critic">
            Emp {empirical}/100
          </span>
        ) : null}
        {classification && classTone && classLabel ? (
          <span
            className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] uppercase tracking-wide ${badgeClass(classTone)}`}
          >
            {classLabel}
          </span>
        ) : null}
      </div>
    );
  }

  return (
    <dl className="grid gap-3 sm:grid-cols-3">
      <div className="space-y-1">
        <dt className="text-[11px] uppercase tracking-wider text-ink-500">
          AI Hypothesis Confidence
        </dt>
        <dd className="font-mono text-lg text-ink-100">{ai}/100</dd>
        <dd className="text-[11px] text-ink-500">Prior belief before backtest</dd>
      </div>
      <div className="space-y-1">
        <dt className="text-[11px] uppercase tracking-wider text-ink-500">
          Empirical Validation Score
        </dt>
        <dd className="font-mono text-lg text-ink-100">
          {empirical != null ? `${empirical}/100` : "—"}
        </dd>
        <dd className="text-[11px] text-ink-500">From backtest & critic</dd>
      </div>
      <div className="space-y-1">
        <dt className="text-[11px] uppercase tracking-wider text-ink-500">
          Final Classification
        </dt>
        <dd>
          {classification && classTone && classLabel ? (
            <span
              className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(classTone)}`}
            >
              {classLabel}
            </span>
          ) : (
            <span className="font-mono text-lg text-ink-500">—</span>
          )}
        </dd>
      </div>
    </dl>
  );
}
