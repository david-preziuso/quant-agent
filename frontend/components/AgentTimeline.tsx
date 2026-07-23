import type { AgentActivityEvent } from "@/lib/types";
import { badgeClass, formatDateTime, statusTone } from "@/lib/format";

interface AgentTimelineProps {
  activities: AgentActivityEvent[];
}

function SummaryBlock({
  label,
  data,
}: {
  label: string;
  data: Record<string, unknown>;
}) {
  const keys = Object.keys(data);
  if (keys.length === 0) return null;
  return (
    <details className="mt-2">
      <summary className="cursor-pointer text-xs text-ink-400 hover:text-ink-300">
        {label}
      </summary>
      <pre className="mt-2 max-h-48 overflow-auto rounded border border-ink-700 bg-ink-950 p-2 font-mono text-[11px] leading-relaxed text-ink-300">
        {JSON.stringify(data, null, 2)}
      </pre>
    </details>
  );
}

export function AgentTimeline({ activities }: AgentTimelineProps) {
  if (activities.length === 0) {
    return (
      <p className="text-sm text-ink-400">No agent activity recorded yet.</p>
    );
  }

  return (
    <ol className="relative space-y-0 border-l border-ink-700 pl-6">
      {activities.map((event) => {
        const tone = statusTone(event.status);
        return (
          <li key={event.activity_id} className="relative pb-8 last:pb-0">
            <span
              className={`absolute -left-[1.55rem] top-1.5 h-2.5 w-2.5 rounded-full border-2 border-ink-900 ${
                tone === "ok"
                  ? "bg-accent"
                  : tone === "bad"
                    ? "bg-red-400"
                    : tone === "active"
                      ? "bg-sky-400"
                      : tone === "warn"
                        ? "bg-amber-400"
                        : "bg-ink-400"
              }`}
            />
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="font-medium text-ink-100">{event.agent_name}</h3>
              <span
                className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(tone)}`}
              >
                {event.status}
              </span>
              {event.retry_count > 0 ? (
                <span className="font-mono text-[10px] text-ink-400">
                  retries {event.retry_count}
                </span>
              ) : null}
            </div>
            <div className="mt-1 font-mono text-xs text-ink-400">
              {formatDateTime(event.started_at)}
              {event.completed_at
                ? ` → ${formatDateTime(event.completed_at)}`
                : ""}
            </div>
            {event.decision ? (
              <p className="mt-2 text-sm text-ink-300">
                <span className="text-ink-400">Decision: </span>
                {event.decision}
              </p>
            ) : null}
            {event.error ? (
              <p className="mt-2 text-sm text-red-300">{event.error}</p>
            ) : null}
            <SummaryBlock label="Input summary" data={event.input_summary} />
            <SummaryBlock label="Output summary" data={event.output_summary} />
          </li>
        );
      })}
    </ol>
  );
}
