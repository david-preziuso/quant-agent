import type { MarketAnomaly } from "@/lib/types";
import { anomalyTypeLabel, signalStrength } from "@/lib/format";

const SIGNAL_STRENGTH_TOOLTIP =
  "Signal Strength represents the magnitude of the observed anomaly relative to its configured detection threshold. It does not represent the probability of future market movement.";

interface AnomalyTableProps {
  anomalies: MarketAnomaly[];
}

function formatMetrics(metrics: Record<string, number>): string {
  const entries = Object.entries(metrics).slice(0, 3);
  if (entries.length === 0) return "—";
  return entries
    .map(([k, v]) => `${k.replace(/_/g, " ")} ${Number.isInteger(v) ? v : v.toFixed(2)}`)
    .join(" · ");
}

export function AnomalyTable({ anomalies }: AnomalyTableProps) {
  if (anomalies.length === 0) {
    return (
      <p className="text-sm text-ink-400">No anomalies detected for this run.</p>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[720px] border-collapse text-left text-sm">
        <thead>
          <tr className="border-b border-ink-700 text-xs uppercase tracking-wider text-ink-400">
            <th className="py-2 pr-3 font-medium">Symbol</th>
            <th className="py-2 pr-3 font-medium">Type</th>
            <th
              className="py-2 pr-3 font-medium"
              title={SIGNAL_STRENGTH_TOOLTIP}
            >
              Signal Strength
            </th>
            <th className="py-2 pr-3 font-medium">Metrics</th>
            <th className="py-2 pr-3 font-medium">As of</th>
            <th className="py-2 font-medium">Description</th>
          </tr>
        </thead>
        <tbody>
          {anomalies.map((a) => {
            const strength = signalStrength(a.severity, a.signal_strength);
            return (
              <tr
                key={a.anomaly_id}
                className="border-b border-ink-800/80 align-top hover:bg-ink-800/40"
              >
                <td className="py-2.5 pr-3 font-mono text-accent">{a.symbol}</td>
                <td className="py-2.5 pr-3 text-xs text-ink-300">
                  {anomalyTypeLabel(a.anomaly_type)}
                </td>
                <td
                  className="py-2.5 pr-3 font-mono text-ink-100"
                  title={SIGNAL_STRENGTH_TOOLTIP}
                >
                  {strength}
                </td>
                <td className="py-2.5 pr-3 font-mono text-[11px] text-ink-500">
                  {formatMetrics(a.supporting_metrics)}
                </td>
                <td className="py-2.5 pr-3 font-mono text-xs text-ink-400">
                  {a.as_of ?? "—"}
                </td>
                <td className="py-2.5 text-ink-300">{a.description}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
