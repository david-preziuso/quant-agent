import { fmtPct } from "@/lib/backtestChart";
import { badgeClass } from "@/lib/format";
import type { ForwardRule, ForwardTracking as ForwardData } from "@/lib/types";

function pct(x: number | null): string {
  return x == null ? "—" : `${x >= 0 ? "+" : ""}${fmtPct(x)}`;
}

const VERDICT_TONE = {
  TRACKING: "active",
  PASSED: "ok",
  FAILED: "bad",
  INCONCLUSIVE: "warn",
} as const;

function Figure({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="font-mono text-sm text-ink-100">{value}</div>
      <div className="text-[10px] uppercase tracking-[0.1em] text-ink-500">{label}</div>
    </div>
  );
}

function RuleCard({ r }: { r: ForwardRule }) {
  const progress = Math.min(r.independent_events / Math.max(r.min_independent_events, 1), 1);
  return (
    <li className="ql-surface-subtle space-y-3 px-4 py-3">
      <div className="flex items-start justify-between gap-3">
        <div>
          <div className="text-sm text-ink-100">{r.title}</div>
          <div className="mt-0.5 font-mono text-[11px] text-ink-500">
            {r.side.toLowerCase()} · {r.holding_period}d hold · since {r.tracking_start}
            {r.document ? ` · ${r.document}` : ""}
          </div>
        </div>
        <span
          className={`shrink-0 rounded border px-1.5 py-0.5 font-mono text-[11px] uppercase ${badgeClass(
            VERDICT_TONE[r.verdict],
          )}`}
        >
          {r.verdict === "TRACKING" ? `${r.days_to_verdict}d to verdict` : r.verdict.toLowerCase()}
        </span>
      </div>
      {r.spec_edited ? (
        <p className="text-xs text-red-300">
          The spec was edited after tracking started, so this record no longer tests the rule
          that was frozen.
        </p>
      ) : null}
      <div className="grid grid-cols-3 gap-3 sm:grid-cols-6">
        <Figure label="closed · open" value={`${r.closed} · ${r.open}`} />
        <Figure label="recorded live" value={`${r.recorded_live} / ${r.signals}`} />
        <Figure label="mean excess" value={pct(r.mean_excess)} />
        <Figure label="95% CI" value={r.ci_low == null ? "—" : `${pct(r.ci_low)}..${pct(r.ci_high)}`} />
        <Figure label="p (one-sided)" value={r.pvalue == null ? "—" : r.pvalue.toFixed(3)} />
        <Figure label="hit rate" value={r.hit_rate == null ? "—" : fmtPct(r.hit_rate)} />
      </div>
      <div>
        <div className="h-1.5 overflow-hidden rounded bg-ink-800">
          <div className="h-full bg-accent/70" style={{ width: `${progress * 100}%` }} />
        </div>
        <div className="mt-1 text-[11px] text-ink-500">
          {r.independent_events} independent events ({r.min_independent_events} needed) in{" "}
          {r.windows} separate windows ({r.min_windows} needed).{" "}
          {r.scored} of {r.closed} closed signals qualified for scoring before overlap removal.{" "}
          {r.verdict_rule}
          {r.withdrawn ? ` ${r.withdrawn} withdrawn signal(s) are not scored.` : ""}
        </div>
      </div>
    </li>
  );
}

export function ForwardTracking({ data }: { data: ForwardData }) {
  return (
    <section className="space-y-3">
      <h2 className="ql-section-label">Forward tracking</h2>
      {data.error ? (
        <p className="rounded border border-red-900/60 bg-red-950/30 px-4 py-3 text-sm text-red-200">
          {data.error}
        </p>
      ) : null}
      {data.rules.length === 0 && !data.error ? (
        <p className="ql-surface-subtle px-4 py-4 text-sm leading-relaxed text-ink-400">
          No rule is frozen for forward tracking yet. A rule that passes its pre-registration gets
          a spec in <code className="font-mono text-[12px] text-ink-300">docs/forward/</code>;
          from its tracking start the autopilot records every new signal each night and scores it
          when the holding period ends.
        </p>
      ) : (
        <ul className="space-y-2">
          {data.rules.map((r) => (
            <RuleCard key={r.name} r={r} />
          ))}
        </ul>
      )}
      <p className="text-xs text-ink-500">
        Signals are scored with the backtest&apos;s own costs and beta hedge. The verdict date and
        bar are fixed in the spec, so the test cannot be stopped early.
      </p>
    </section>
  );
}
