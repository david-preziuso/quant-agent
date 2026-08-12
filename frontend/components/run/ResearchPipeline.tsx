import Link from "next/link";
import {
  countValue,
  PIPELINE_STAGES,
  resolveStageStatus,
  type PipelineStageStatus,
} from "@/lib/runPipeline";
import type { ResearchRunCounts, ResearchRunState } from "@/lib/types";

interface ResearchPipelineProps {
  runId: string;
  counts: ResearchRunCounts;
  state: ResearchRunState;
}

function stageClasses(status: PipelineStageStatus): string {
  switch (status) {
    case "active":
      return "text-accent";
    case "complete":
      return "text-ink-100";
    case "failed":
      return "text-red-300";
    case "skipped":
      return "text-ink-600";
    default:
      return "text-ink-500";
  }
}

export function ResearchPipeline({ runId, counts, state }: ResearchPipelineProps) {
  return (
    <section
      className="ql-surface px-4 py-4 sm:px-5"
      aria-label="Research pipeline"
    >
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="ql-section-label">Research Pipeline</h2>
        <p className="text-[11px] text-ink-500">Counts are observations, not progress %</p>
      </div>
      <ol className="flex gap-1 overflow-x-auto pb-1 sm:gap-0">
        {PIPELINE_STAGES.map((stage, i) => {
          const value = countValue(counts, stage.key);
          const status = resolveStageStatus(i, state, value);
          const href = stage.tab
            ? `/runs/${runId}?tab=${stage.tab}`
            : `/runs/${runId}`;
          return (
            <li
              key={stage.key}
              className="flex min-w-[5.5rem] flex-1 items-stretch sm:min-w-0"
            >
              <Link
                href={href}
                className={`ql-focus group flex w-full flex-col rounded px-2 py-2 transition-colors hover:bg-ink-800/50 ${stageClasses(status)}`}
              >
                <div className="flex items-center gap-2">
                  <span
                    className={`font-mono text-xl font-medium tracking-tight sm:text-2xl ${
                      status === "active" ? "animate-pulse-soft" : ""
                    }`}
                  >
                    {value}
                  </span>
                  {status === "active" ? (
                    <span className="h-1.5 w-1.5 rounded-full bg-accent animate-pulse-soft" />
                  ) : null}
                </div>
                <span className="mt-1 text-[10px] uppercase tracking-[0.12em] text-ink-500 group-hover:text-ink-400">
                  {stage.shortLabel}
                </span>
                <span className="sr-only">{status}</span>
              </Link>
              {i < PIPELINE_STAGES.length - 1 ? (
                <span
                  className="hidden self-center px-0.5 font-mono text-ink-700 sm:inline"
                  aria-hidden
                >
                  →
                </span>
              ) : null}
            </li>
          );
        })}
      </ol>
    </section>
  );
}
