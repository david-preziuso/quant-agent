import { EmptyState } from "@/components/run/EmptyState";
import { formatDateTime } from "@/lib/format";
import { friendlyAgentLabel, isRunActive } from "@/lib/runPipeline";
import type { AgentActivityEvent, ResearchRunState } from "@/lib/types";

interface AgentActivityTimelineProps {
  activities: AgentActivityEvent[];
  state: ResearchRunState;
  compact?: boolean;
}

function activityHeadline(event: AgentActivityEvent): string {
  if (event.decision?.trim()) return event.decision.trim();
  const out = event.output_summary || {};
  const parts: string[] = [];
  if (typeof out.anomalies === "number") parts.push(`Detected ${out.anomalies} anomalies`);
  if (typeof out.opportunities === "number")
    parts.push(`Ranked ${out.opportunities} opportunities`);
  if (typeof out.hypotheses_generated === "number")
    parts.push(`Generated ${out.hypotheses_generated} hypotheses`);
  if (typeof out.follow_ups_created === "number")
    parts.push(`${out.follow_ups_created} follow-ups created`);
  if (typeof out.memory_matches === "number")
    parts.push(`${out.memory_matches} memory matches`);
  if (typeof out.same_run_followups_started === "number")
    parts.push(`${out.same_run_followups_started} follow-ups executing`);
  if (typeof out.promising === "number")
    parts.push(
      `Critic: ${out.promising} promising, ${out.needs_more_research ?? 0} need research`,
    );
  if (typeof out.reports_generated === "number")
    parts.push(`Generated ${out.reports_generated} reports`);
  if (parts.length) return parts[0];
  const label = friendlyAgentLabel(event.agent_name);
  if (event.status === "STARTED") return `${label} started`;
  if (event.status === "SUCCEEDED") return `${label} completed`;
  if (event.status === "FAILED") return `${label} failed`;
  if (event.status === "RETRYING") return `${label} retrying`;
  return label;
}

function timeOnly(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return formatDateTime(iso);
  return d.toLocaleTimeString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

export function AgentActivityTimeline({
  activities,
  state,
  compact = false,
}: AgentActivityTimelineProps) {
  const rows = compact ? activities.slice(-8) : activities;
  const active = isRunActive(state);

  return (
    <section className="space-y-3">
      <h2 className="ql-section-label">Agent Activity</h2>
      {rows.length === 0 ? (
        <EmptyState
          title={
            active
              ? "Waiting for the first agent step…"
              : "No agent activity was recorded for this run."
          }
        />
      ) : (
        <ol className="relative space-y-0 border-l border-ink-700 pl-4">
          {rows.map((event) => {
            const running = event.status === "STARTED" || event.status === "RETRYING";
            return (
              <li key={event.activity_id} className="relative pb-4 last:pb-0">
                <span
                  className={`absolute -left-[1.15rem] top-1.5 h-2 w-2 rounded-full ${
                    event.status === "FAILED"
                      ? "bg-red-400"
                      : running
                        ? "bg-accent animate-pulse-soft"
                        : event.status === "SUCCEEDED"
                          ? "bg-accent/70"
                          : "bg-ink-500"
                  }`}
                  aria-hidden
                />
                <div className="font-mono text-[10px] tabular-nums text-ink-500">
                  {timeOnly(event.started_at)}
                </div>
                <p className="mt-0.5 text-sm leading-snug text-ink-200">
                  {activityHeadline(event)}
                </p>
                {event.error ? (
                  <p className="mt-1 text-xs text-red-300">{event.error}</p>
                ) : null}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
