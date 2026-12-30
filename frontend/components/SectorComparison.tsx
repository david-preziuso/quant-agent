import { fmtPct } from "@/lib/backtestChart";
import type { PerformanceMetrics } from "@/lib/types";

function signed(x: number): string {
  return `${x >= 0 ? "+" : ""}${fmtPct(x)}`;
}

/** Is the edge the rule's own, or just its sector beating the market? */
export function SectorComparison({ metrics }: { metrics: PerformanceMetrics }) {
  const s = metrics.sector_comparison;
  if (!s) return null;
  const figures: Array<[string, string]> = [
    ["mean excess vs market", signed(s.market_mean_excess)],
    ["mean excess vs own sector", signed(s.mean_excess)],
    ["p-value vs own sector", s.pvalue == null ? "—" : s.pvalue.toFixed(3)],
  ];
  return (
    <div className="ql-surface-subtle space-y-3 px-4 py-3">
      <h3 className="text-xs uppercase tracking-wider text-ink-500">Compared with its own sector</h3>
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
        {figures.map(([label, value]) => (
          <div key={label}>
            <div className="font-mono text-sm text-ink-100">{value}</div>
            <div className="text-[10px] uppercase tracking-[0.1em] text-ink-500">{label}</div>
          </div>
        ))}
      </div>
      <p className="text-[11px] leading-relaxed text-ink-500">
        {s.market_mean_excess > 0 && s.mean_excess <= 0
          ? "The gain over the market comes from the sector, not from the rule. "
          : ""}
        Each trade against the average stock of its sector over the same days, every stock hedged
        by its own beta. Shown for context: the verdict does not use it.
      </p>
    </div>
  );
}
