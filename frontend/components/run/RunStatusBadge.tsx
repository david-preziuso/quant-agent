import { badgeClass, stateTone } from "@/lib/format";
import { displayRunStatus } from "@/lib/runPipeline";
import type { ResearchRunState } from "@/lib/types";

interface RunStatusBadgeProps {
  state: ResearchRunState;
  className?: string;
}

export function RunStatusBadge({ state, className = "" }: RunStatusBadgeProps) {
  const display = displayRunStatus(state);
  const tone = stateTone(state);
  const active = display === "RUNNING";

  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[10px] uppercase tracking-[0.12em] ${badgeClass(tone)} ${className}`}
      aria-label={`Run status: ${display}`}
    >
      {active ? (
        <span className="h-1.5 w-1.5 rounded-full bg-current animate-pulse-soft" aria-hidden />
      ) : null}
      {display}
    </span>
  );
}
