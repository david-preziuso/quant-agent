import type { ResearchLearning } from "@/lib/types";
import { badgeClass, evaluationStatusLabel, statusTone } from "@/lib/format";

interface WhatTheAiLearnedProps {
  learnings: ResearchLearning[];
  duplicateNote?: string | null;
  executiveSummary?: string;
}

export function WhatTheAiLearned({
  learnings,
  duplicateNote,
  executiveSummary,
}: WhatTheAiLearnedProps) {
  if (learnings.length === 0 && !duplicateNote && !executiveSummary) {
    return null;
  }

  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          What the AI Learned
        </h2>
        <p className="mt-1 max-w-2xl text-xs text-ink-500">
          Synthesized conclusions from completed experiments only. Pipeline counts and
          IDs are omitted — see Run Summary and hypothesis drill-downs for operational
          detail.
        </p>
      </div>

      {executiveSummary && learnings.length === 0 ? (
        <p className="max-w-3xl text-sm leading-relaxed text-ink-200">{executiveSummary}</p>
      ) : null}

      <div className="space-y-5">
        {learnings.map((learning, idx) => (
          <article key={`${learning.hypothesis_title}-${idx}`} className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              {learning.symbol ? (
                <span className="font-mono text-sm text-accent">{learning.symbol}</span>
              ) : null}
              {learning.classification ? (
                <span
                  className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(statusTone(learning.classification))}`}
                >
                  {evaluationStatusLabel(learning.classification)}
                </span>
              ) : null}
              <span className="text-xs text-ink-500">{learning.hypothesis_title}</span>
            </div>
            <p className="max-w-3xl text-sm leading-relaxed text-ink-200">
              {learning.statement}
            </p>
            {Object.keys(learning.grounded_metrics).length > 0 ? (
              <div className="flex flex-wrap gap-3 font-mono text-[11px] text-ink-500">
                {learning.grounded_metrics.sharpe != null ? (
                  <span>Sharpe {learning.grounded_metrics.sharpe.toFixed(2)}</span>
                ) : null}
                {learning.grounded_metrics.max_drawdown != null ? (
                  <span>
                    Max DD {(learning.grounded_metrics.max_drawdown * 100).toFixed(1)}%
                  </span>
                ) : null}
                {learning.grounded_metrics.excess_return != null ? (
                  <span>
                    Excess {(learning.grounded_metrics.excess_return * 100).toFixed(1)}%
                  </span>
                ) : null}
                {learning.grounded_metrics.n_trades != null ? (
                  <span>Trades {Math.round(learning.grounded_metrics.n_trades)}</span>
                ) : null}
              </div>
            ) : null}
          </article>
        ))}
      </div>

      {duplicateNote ? (
        <p className="max-w-3xl border-t border-ink-800/60 pt-4 text-sm leading-relaxed text-ink-400">
          {duplicateNote}
        </p>
      ) : null}
    </section>
  );
}
