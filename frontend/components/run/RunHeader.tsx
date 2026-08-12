import { CopyIdButton } from "@/components/run/CopyIdButton";
import { ElapsedTimer } from "@/components/run/ElapsedTimer";
import { RunActions } from "@/components/run/RunActions";
import { RunStatusBadge } from "@/components/run/RunStatusBadge";
import { formatDateTime, shortId } from "@/lib/format";
import {
  activeStageIndex,
  displayRunStatus,
  PIPELINE_STAGES,
  stageStatusLabel,
} from "@/lib/runPipeline";
import type { ResearchRunDetail } from "@/lib/types";

interface RunHeaderProps {
  run: ResearchRunDetail;
}

export function RunHeader({ run }: RunHeaderProps) {
  const display = displayRunStatus(run.state);
  const stageIdx = Math.min(
    activeStageIndex(run.state),
    PIPELINE_STAGES.length - 1,
  );
  const stageNum = display === "COMPLETED" ? PIPELINE_STAGES.length : Math.max(1, stageIdx + 1);
  const progressPct =
    display === "COMPLETED"
      ? 100
      : display === "FAILED"
        ? Math.round(((stageIdx + 1) / PIPELINE_STAGES.length) * 100)
        : Math.round((stageNum / PIPELINE_STAGES.length) * 100);

  const title =
    run.trigger === "SCHEDULED"
      ? "Scheduled market research"
      : "Market anomaly research";

  return (
    <header className="space-y-5">
      <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
        <div className="min-w-0 space-y-3">
          <div className="flex flex-wrap items-center gap-3">
            <h1 className="text-2xl font-semibold tracking-tight text-ink-100 sm:text-[1.75rem]">
              Research Run
            </h1>
            <RunStatusBadge state={run.state} />
          </div>
          <p className="text-sm text-ink-300">
            {title}
            <span className="text-ink-600"> · </span>
            <span className="capitalize text-ink-400">
              {run.trigger.toLowerCase()}
            </span>
            <span className="text-ink-600"> · </span>
            <span className="text-ink-400">{formatDateTime(run.started_at)}</span>
          </p>
          <div className="space-y-2">
            <p className="text-sm leading-relaxed text-ink-200">
              {stageStatusLabel(run.state)}
            </p>
            {display === "RUNNING" || display === "PENDING" ? (
              <p className="ql-mono-meta">
                Stage {stageNum} of {PIPELINE_STAGES.length}
                {PIPELINE_STAGES[stageIdx] ? (
                  <>
                    {" "}
                    · {PIPELINE_STAGES[Math.min(stageIdx, PIPELINE_STAGES.length - 1)].label}
                  </>
                ) : null}
              </p>
            ) : null}
            <div
              className="h-1 max-w-md overflow-hidden rounded-full bg-ink-800"
              role="progressbar"
              aria-valuenow={progressPct}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-label="Research pipeline progress"
            >
              <div
                className={`h-full rounded-full transition-all duration-500 ${
                  display === "FAILED" ? "bg-red-400/70" : "bg-accent/80"
                }`}
                style={{ width: `${Math.max(4, progressPct)}%` }}
              />
            </div>
          </div>
          {run.error ? (
            <p className="max-w-2xl text-sm text-red-300">{run.error}</p>
          ) : null}
        </div>
        <RunActions
          runId={run.research_run_id}
          state={run.state}
          startedAt={run.started_at}
          completedAt={run.completed_at}
        />
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 border-t border-ink-800/80 pt-3">
        <CopyIdButton id={run.research_run_id} label={`ID ${shortId(run.research_run_id, 8)}`} />
        <span className="ql-mono-meta">Universe from run config</span>
        <ElapsedTimer
          startedAt={run.started_at}
          completedAt={run.completed_at}
          state={run.state}
        />
        {run.completed_at ? (
          <span className="ql-mono-meta">Completed {formatDateTime(run.completed_at)}</span>
        ) : null}
      </div>
    </header>
  );
}
