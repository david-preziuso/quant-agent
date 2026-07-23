import Link from "next/link";
import type { ResearchRunDetail } from "@/lib/types";
import { badgeClass, formatDateTime, shortId, stateTone } from "@/lib/format";

interface RunListProps {
  runs: ResearchRunDetail[];
}

export function RunList({ runs }: RunListProps) {
  if (runs.length === 0) {
    return (
      <p className="text-sm text-ink-400">
        No research runs yet. Trigger a cycle to start.
      </p>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] border-collapse text-left text-sm">
        <thead>
          <tr className="border-b border-ink-700 text-xs uppercase tracking-wider text-ink-400">
            <th className="py-2 pr-3 font-medium">Run</th>
            <th className="py-2 pr-3 font-medium">State</th>
            <th className="py-2 pr-3 font-medium">Trigger</th>
            <th className="py-2 pr-3 font-medium">Started</th>
            <th className="py-2 font-medium">Findings</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => (
            <tr
              key={run.research_run_id}
              className="border-b border-ink-800/80 hover:bg-ink-800/40"
            >
              <td className="py-2.5 pr-3">
                <Link
                  href={`/runs/${run.research_run_id}`}
                  className="font-mono text-accent hover:underline"
                >
                  {shortId(run.research_run_id)}
                </Link>
              </td>
              <td className="py-2.5 pr-3">
                <span
                  className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(stateTone(run.state))}`}
                >
                  {run.state}
                </span>
              </td>
              <td className="py-2.5 pr-3 font-mono text-xs text-ink-300">
                {run.trigger}
              </td>
              <td className="py-2.5 pr-3 font-mono text-xs text-ink-400">
                {formatDateTime(run.started_at)}
              </td>
              <td className="py-2.5 font-mono text-xs text-ink-300">
                {run.counts.anomalies_detected}a /{" "}
                {run.counts.hypotheses_generated}h /{" "}
                {run.counts.promising}p
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
