import type { MarketAnomaly } from "@/lib/types";
import { formatPct } from "@/lib/format";

interface AnomalyTableProps {
  anomalies: MarketAnomaly[];
}

export function AnomalyTable({ anomalies }: AnomalyTableProps) {
  if (anomalies.length === 0) {
    return (
      <p className="text-sm text-ink-400">No anomalies detected for this run.</p>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] border-collapse text-left text-sm">
        <thead>
          <tr className="border-b border-ink-700 text-xs uppercase tracking-wider text-ink-400">
            <th className="py-2 pr-3 font-medium">Symbol</th>
            <th className="py-2 pr-3 font-medium">Type</th>
            <th className="py-2 pr-3 font-medium">Severity</th>
            <th className="py-2 pr-3 font-medium">As of</th>
            <th className="py-2 font-medium">Description</th>
          </tr>
        </thead>
        <tbody>
          {anomalies.map((a) => (
            <tr
              key={a.anomaly_id}
              className="border-b border-ink-800/80 align-top hover:bg-ink-800/40"
            >
              <td className="py-2.5 pr-3 font-mono text-accent">{a.symbol}</td>
              <td className="py-2.5 pr-3 font-mono text-xs text-ink-300">
                {a.anomaly_type}
              </td>
              <td className="py-2.5 pr-3 font-mono text-ink-100">
                {formatPct(a.severity)}
              </td>
              <td className="py-2.5 pr-3 font-mono text-xs text-ink-400">
                {a.as_of ?? "—"}
              </td>
              <td className="py-2.5 text-ink-300">{a.description}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
