import type { HypothesisPipelineOutcome, PipelineStageEvent } from "@/lib/types";
import {
  badgeClass,
  formatDateTime,
  pipelineOutcomeLabel,
  pipelineOutcomeTone,
} from "@/lib/format";

interface HypothesisPipelineProps {
  stages: PipelineStageEvent[];
  outcome?: HypothesisPipelineOutcome | null;
  reason?: string | null;
}

export function HypothesisPipeline({
  stages,
  outcome,
  reason,
}: HypothesisPipelineProps) {
  return (
    <div className="space-y-4">
      {outcome ? (
        <div className="flex flex-wrap items-center gap-3">
          <span
            className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(pipelineOutcomeTone(outcome))}`}
          >
            {pipelineOutcomeLabel(outcome)}
          </span>
          {reason ? (
            <p className="text-sm text-ink-400">{reason}</p>
          ) : null}
        </div>
      ) : null}

      {stages.length === 0 ? (
        <p className="text-sm text-ink-400">No pipeline stages recorded.</p>
      ) : (
        <ol className="relative space-y-0 border-l border-ink-700 pl-5">
          {stages.map((stage, i) => (
            <li key={`${stage.stage}-${stage.timestamp ?? i}`} className="relative pb-5 last:pb-0">
              <span className="absolute -left-[1.4rem] top-1.5 h-2.5 w-2.5 rounded-full border border-accent/60 bg-ink-900" />
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <span className="text-sm font-medium text-ink-100">
                  {stage.agent_name || stage.stage}
                </span>
                <span className="font-mono text-[10px] uppercase tracking-wide text-ink-500">
                  {stage.status}
                </span>
              </div>
              {stage.timestamp ? (
                <div className="mt-0.5 font-mono text-[11px] text-ink-500">
                  {formatDateTime(stage.timestamp)}
                </div>
              ) : null}
              {stage.summary ? (
                <p className="mt-1 text-sm text-ink-300">{stage.summary}</p>
              ) : null}
              {stage.reason ? (
                <p className="mt-1 text-xs text-amber-300/90">{stage.reason}</p>
              ) : null}
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}
