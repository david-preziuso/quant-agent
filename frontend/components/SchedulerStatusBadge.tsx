import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { SchedulerStatus } from "@/lib/types";

async function loadStatus(): Promise<SchedulerStatus | null> {
  try {
    return await api.getSchedulerStatus();
  } catch {
    return null;
  }
}

export async function SchedulerStatusBadge() {
  const status = await loadStatus();
  if (!status) {
    return (
      <span className="font-mono text-[11px] text-ink-500">
        Scheduler unavailable
      </span>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 font-mono text-[11px] text-ink-400">
      <span
        className={
          status.enabled
            ? "text-accent"
            : "text-ink-500"
        }
      >
        Scheduler {status.enabled ? "enabled" : "disabled"}
      </span>
      <span>
        next{" "}
        {status.next_run
          ? formatDateTime(status.next_run)
          : status.enabled
            ? `${status.configured_run_time} ${status.timezone}`
            : "—"}
      </span>
      {status.is_trading_day_today ? (
        <span className="text-ink-500">trading day</span>
      ) : (
        <span className="text-ink-500">non-trading day</span>
      )}
    </div>
  );
}
