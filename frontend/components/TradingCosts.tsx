import { fmtPct } from "@/lib/backtestChart";
import type { PerformanceMetrics } from "@/lib/types";

function signed(x: number | null | undefined): string {
  return x == null ? "—" : `${x >= 0 ? "+" : ""}${fmtPct(x)}`;
}

function Figure({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div>
      <div className="font-mono text-sm text-ink-100">{value}</div>
      <div className="text-[10px] uppercase tracking-[0.1em] text-ink-500">{label}</div>
      {note ? <div className="mt-0.5 text-[11px] text-ink-500">{note}</div> : null}
    </div>
  );
}

/** Trading costs behind a result: what each trade paid, and what the result
 *  would have been at the old flat fee. */
export function TradingCosts({ metrics }: { metrics: PerformanceMetrics }) {
  if (metrics.cost_model !== "REALISTIC" || metrics.mean_cost_bps_per_side == null) {
    return (
      <p className="ql-surface-subtle px-4 py-3 text-xs text-ink-400">
        Trading costs: a flat {metrics.cost_model === "FLAT" ? "" : "5 bps "}fee a side on every
        trade. Measured before realistic costs (methodology v7); a re-test will price each trade
        by its stock&apos;s spread and market impact.
      </p>
    );
  }
  const real = metrics.event_mean_excess_return;
  const flat = metrics.flat_cost_event_mean_excess;
  const floor = metrics.flat_cost_bps_per_side ?? 5;
  const drag = real != null && flat != null ? real - flat : null;
  return (
    <div className="ql-surface-subtle space-y-3 px-4 py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-xs uppercase tracking-wider text-ink-500">Trading costs</h3>
        <span className="font-mono text-[11px] text-ink-500">realistic · floor {floor} bps a side</span>
      </div>
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <Figure
          label="avg fee a side"
          value={`${metrics.mean_cost_bps_per_side.toFixed(1)} bps`}
          note={`vs ${floor} bps flat`}
        />
        <Figure label="mean excess, realistic fees" value={signed(real)} />
        <Figure label="mean excess, flat fee" value={signed(flat)} />
        <Figure label="cost of realism per trade" value={signed(drag)} />
      </div>
      <p className="text-[11px] leading-relaxed text-ink-500">
        Each trade pays a modelled half-spread plus the price impact of a $1M order, from the
        stock&apos;s volatility and dollar volume over the 20 days before the signal, and never less
        than the flat fee. The headline results and p-values use the realistic fees.
      </p>
    </div>
  );
}
