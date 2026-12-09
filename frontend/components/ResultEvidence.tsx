"use client";

import { useState } from "react";
import { fmtPct } from "@/lib/backtestChart";
import type { PerformanceMetrics } from "@/lib/types";

/* Event-study evidence charts: the average return path after a signal, and
 * results by year and by market condition. Polarity is the only colour job:
 * teal above zero, red below (the app's existing positive/negative inks);
 * every value also carries a sign in its label and tooltip. */

const POS = "#a78bfa";
const NEG = "#f87171";
const MUTED = "#64748b";
const GRID = "#243041";
const BASE = "#334155";
const MIN_YEAR_EVENTS = 5;

function signed(x: number | null | undefined, digits = 2): string {
  if (x == null || !Number.isFinite(x)) return "—";
  return `${x >= 0 ? "+" : ""}${fmtPct(x, digits)}`;
}

interface PathPoint {
  day: number;
  mean: number;
  ci_low?: number | null;
  ci_high?: number | null;
  n?: number | null;
}

interface WindowRow {
  start: string;
  independent_event_count?: number;
  independent_mean_excess_return?: number;
}

type RegimeRow = { independent_event_count?: number; independent_mean_excess_return?: number };

function niceRange(values: number[]): [number, number] {
  const lo = Math.min(0, ...values);
  const hi = Math.max(0, ...values);
  const pad = (hi - lo || 0.01) * 0.12;
  return [lo - (lo < 0 ? pad : 0), hi + (hi > 0 ? pad : 0)];
}

/** Positioned in percent of the chart box, so it tracks the responsive SVG. */
function Tooltip({ left, top, lines }: { left: number; top: number; lines: string[] }) {
  return (
    <div
      className="pointer-events-none absolute z-10 -translate-x-1/2 -translate-y-full whitespace-nowrap rounded border border-ink-700 bg-ink-950/95 px-2 py-1 font-mono text-[11px] text-ink-300 shadow"
      style={{ left: `${left}%`, top: `calc(${top}% - 8px)` }}
    >
      {lines.map((l) => (
        <div key={l}>{l}</div>
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------- path */

function pathFromMetrics(m: PerformanceMetrics): { points: PathPoint[]; daily: boolean } {
  const extra = m as PerformanceMetrics & { excess_path?: PathPoint[] | null };
  if (extra.excess_path && extra.excess_path.length > 1) {
    return { points: [{ day: 0, mean: 0, ci_low: 0, ci_high: 0 }, ...extra.excess_path], daily: true };
  }
  const hb = (m as { horizon_breakdown?: Record<string, { mean_excess_return?: number; event_count?: number }> })
    .horizon_breakdown;
  if (!hb) return { points: [], daily: false };
  const pts = Object.entries(hb)
    .map(([k, v]) => ({ day: parseInt(k, 10), mean: v.mean_excess_return ?? NaN, n: v.event_count }))
    .filter((p) => Number.isFinite(p.day) && Number.isFinite(p.mean))
    .sort((a, b) => a.day - b.day);
  return { points: pts.length ? [{ day: 0, mean: 0 }, ...pts] : [], daily: false };
}

export function ReturnPath({ metrics, side }: { metrics: PerformanceMetrics; side?: string }) {
  const { points, daily } = pathFromMetrics(metrics);
  const [hover, setHover] = useState<number | null>(null);
  if (points.length < 2) return null;

  const W = 960, H = 230, L = 52, R = 16, T = 16, B = 30;
  const iw = W - L - R, ih = H - T - B;
  const maxDay = points[points.length - 1].day;
  const vals = points.flatMap((p) => [p.mean, p.ci_low ?? p.mean, p.ci_high ?? p.mean]);
  const [lo, hi] = niceRange(vals);
  const x = (d: number) => L + (d / maxDay) * iw;
  const y = (v: number) => T + ((hi - v) / (hi - lo)) * ih;
  const line = points.map((p, i) => `${i ? "L" : "M"}${x(p.day)},${y(p.mean)}`).join("");
  const hasBand = daily && points.some((p) => p.ci_low != null && p.ci_high != null);
  const band = hasBand
    ? points.map((p, i) => `${i ? "L" : "M"}${x(p.day)},${y(p.ci_high ?? p.mean)}`).join("") +
      [...points].reverse().map((p) => `L${x(p.day)},${y(p.ci_low ?? p.mean)}`).join("") +
      "Z"
    : "";
  const final = points[points.length - 1].mean;
  const color = final >= 0 ? POS : NEG;
  const ticks = [lo, 0, hi].filter((v, i, a) => a.indexOf(v) === i);
  const dayTicks = Array.from(new Set([0, Math.round(maxDay / 2), maxDay]));
  const hp = hover != null ? points[hover] : null;

  function onMove(e: React.MouseEvent<SVGRectElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const day = ((e.clientX - box.left) / box.width) * maxDay;
    let best = 0;
    points.forEach((p, i) => {
      if (Math.abs(p.day - day) < Math.abs(points[best].day - day)) best = i;
    });
    setHover(best);
  }

  return (
    <figure className="space-y-2">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-xs uppercase tracking-wider text-ink-500">
          Average return after a signal
        </span>
        <span className="font-mono text-[11px] text-ink-500">
          {side === "SHORT" ? "short stock / long SPY" : "long stock / short SPY"}, beta-hedged, after fees
        </span>
      </figcaption>
      <div className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img"
          aria-label={`Average hedged excess return by day after the signal; ${signed(final)} by day ${maxDay}`}>
          {ticks.map((v) => (
            <g key={v}>
              <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={v === 0 ? BASE : GRID} strokeWidth={1} />
              <text x={L - 8} y={y(v) + 4} textAnchor="end" className="fill-ink-500 font-mono text-[10px]">
                {signed(v, 1)}
              </text>
            </g>
          ))}
          {dayTicks.map((d) => (
            <text key={d} x={x(d)} y={H - 10}
              textAnchor={d === 0 ? "start" : d === maxDay ? "end" : "middle"}
              className="fill-ink-500 font-mono text-[10px]">
              {d === 0 ? "entry" : `day ${d}`}
            </text>
          ))}
          {hasBand ? <path d={band} fill={color} opacity={0.12} /> : null}
          <path d={line} fill="none" stroke={color} strokeWidth={2} strokeLinejoin="round" />
          {!daily
            ? points.slice(1).map((p) => (
                <circle key={p.day} cx={x(p.day)} cy={y(p.mean)} r={4} fill={color} stroke="#111821" strokeWidth={2} />
              ))
            : null}
          <text x={x(maxDay) - 4} y={y(final) - 8} textAnchor="end" className="fill-ink-100 font-mono text-[11px]">
            {signed(final)}
          </text>
          {hp ? (
            <g>
              <line x1={x(hp.day)} x2={x(hp.day)} y1={T} y2={T + ih} stroke={MUTED} strokeWidth={1} />
              <circle cx={x(hp.day)} cy={y(hp.mean)} r={4} fill={color} stroke="#111821" strokeWidth={2} />
            </g>
          ) : null}
          <rect x={L} y={T} width={iw} height={ih} fill="transparent"
            onMouseMove={onMove} onMouseLeave={() => setHover(null)} />
        </svg>
        {hp ? (
          <Tooltip
            left={(x(hp.day) / W) * 100}
            top={(y(hp.mean) / H) * 100}
            lines={[
              hp.day === 0 ? "entry" : `day ${hp.day}`,
              `mean ${signed(hp.mean)}`,
              ...(hp.ci_low != null && hp.ci_high != null && hp.day > 0
                ? [`95% ${signed(hp.ci_low)} .. ${signed(hp.ci_high)}`]
                : []),
              ...(hp.n ? [`${hp.n.toLocaleString()} events`] : []),
            ]}
          />
        ) : null}
      </div>
      <p className="text-[11px] leading-relaxed text-ink-500">
        {daily
          ? "Mean excess return of independent (non-overlapping) events from the entry to each day of the hold, with an approximate 95% band (events on the same dates move together, so the true band is somewhat wider). A real effect builds steadily; one that peaks early and fades, or stays inside the band around zero, is weak."
          : "Only the 1-, 3-, 5-, 10-day and holding-period averages were stored for this result; a re-test records the full daily path with its uncertainty band."}
      </p>
    </figure>
  );
}

/* ------------------------------------------------------------ by year */

export function ByYear({ metrics }: { metrics: PerformanceMetrics }) {
  const rows = ((metrics as { rolling_windows?: WindowRow[] | null }).rolling_windows ?? [])
    .map((w) => ({
      year: Number(w.start.slice(0, 4)),
      n: w.independent_event_count ?? 0,
      mean: w.independent_mean_excess_return ?? 0,
    }))
    .filter((r) => Number.isFinite(r.year));
  const [hover, setHover] = useState<number | null>(null);
  if (rows.length < 2) return null;

  const tested = rows.filter((r) => r.n >= MIN_YEAR_EVENTS);
  const total = tested.reduce((s, r) => s + r.n, 0);
  const sum = tested.reduce((s, r) => s + r.n * r.mean, 0);
  let best: (typeof rows)[number] | null = null;
  let without: number | null = null;
  if (tested.length >= 3 && total > 0) {
    for (const r of tested) {
      const w = (sum - r.n * r.mean) / (total - r.n);
      if (without == null || w < without) {
        without = w;
        best = r;
      }
    }
  }

  const W = 640, H = 200, L = 52, R = 8, T = 18, B = 28;
  const iw = W - L - R, ih = H - T - B;
  const [lo, hi] = niceRange(tested.map((r) => r.mean));
  const y = (v: number) => T + ((hi - v) / (hi - lo)) * ih;
  const slot = iw / rows.length;
  const bw = Math.max(Math.min(slot - 2, 28), 4);
  const hr = hover != null ? rows[hover] : null;

  return (
    <figure className="space-y-2">
      <figcaption className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-xs uppercase tracking-wider text-ink-500">By year</span>
        {best && without != null ? (
          <span className={`font-mono text-[11px] ${without > 0 ? "text-ink-400" : "text-red-300"}`}>
            without {best.year}: {signed(without)} a trade
          </span>
        ) : null}
      </figcaption>
      <div className="relative">
        <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img"
          aria-label="Mean excess return per trade for each calendar year">
          {[lo, 0, hi].filter((v, i, a) => a.indexOf(v) === i).map((v) => (
            <g key={v}>
              <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={v === 0 ? BASE : GRID} strokeWidth={1} />
              <text x={L - 8} y={y(v) + 4} textAnchor="end" className="fill-ink-500 font-mono text-[10px]">
                {signed(v, 1)}
              </text>
            </g>
          ))}
          {rows.map((r, i) => {
            const cx = L + slot * i + slot / 2;
            const ok = r.n >= MIN_YEAR_EVENTS;
            const top = Math.min(y(r.mean), y(0));
            const h = Math.max(Math.abs(y(r.mean) - y(0)), ok ? 1 : 0);
            return (
              <g key={r.year} onMouseEnter={() => setHover(i)} onMouseLeave={() => setHover(null)}>
                <rect x={cx - slot / 2} y={T} width={slot} height={ih} fill="transparent" />
                {ok ? (
                  <rect x={cx - bw / 2} y={top} width={bw} height={h} rx={Math.min(4, h / 2)}
                    fill={r.mean >= 0 ? POS : NEG} opacity={hover == null || hover === i ? 0.9 : 0.45} />
                ) : (
                  <circle cx={cx} cy={y(0)} r={2} fill={MUTED} />
                )}
                {best && r.year === best.year ? (
                  <text x={cx} y={(r.mean >= 0 ? top : top + h) + (r.mean >= 0 ? -5 : 12)} textAnchor="middle"
                    className="fill-ink-300 font-mono text-[10px]">best</text>
                ) : null}
                {i % (rows.length > 10 ? 2 : 1) === 0 || i === rows.length - 1 ? (
                  <text x={cx} y={H - 9} textAnchor="middle" className="fill-ink-500 font-mono text-[10px]">
                    {rows.length > 10 ? `'${String(r.year).slice(2)}` : r.year}
                  </text>
                ) : null}
              </g>
            );
          })}
        </svg>
        {hr ? (
          <Tooltip
            left={((L + slot * (hover ?? 0) + slot / 2) / W) * 100}
            top={(Math.min(y(hr.mean), y(0)) / H) * 100}
            lines={[
              String(hr.year),
              hr.n >= MIN_YEAR_EVENTS ? `mean ${signed(hr.mean)} a trade` : "too few events",
              `${hr.n.toLocaleString()} independent events`,
            ]}
          />
        ) : null}
      </div>
    </figure>
  );
}

/* ------------------------------------------------------- by market */

const REGIME_LABEL: Record<string, string> = {
  BULL: "SPY above 200-day avg",
  BEAR: "SPY below 200-day avg",
  LOW_VOL: "calm market",
  HIGH_VOL: "volatile market",
};

export function ByMarket({ metrics }: { metrics: PerformanceMetrics }) {
  const reg = (metrics as { regime_breakdown?: Record<string, RegimeRow> | null }).regime_breakdown;
  if (!reg) return null;
  const rows = ["BULL", "BEAR", "LOW_VOL", "HIGH_VOL"]
    .filter((k) => reg[k])
    .map((k) => ({
      key: k,
      n: reg[k].independent_event_count ?? 0,
      mean: reg[k].independent_mean_excess_return ?? 0,
    }));
  if (!rows.length) return null;
  const max = Math.max(...rows.map((r) => Math.abs(r.mean)), 1e-6);
  return (
    <figure className="space-y-2">
      <figcaption className="text-xs uppercase tracking-wider text-ink-500">By market condition</figcaption>
      <ul className="space-y-1.5">
        {rows.map((r) => {
          const pct = (Math.abs(r.mean) / max) * 50;
          return (
            <li key={r.key} className="grid grid-cols-[140px_1fr_72px] items-center gap-3 text-xs"
              title={`${REGIME_LABEL[r.key]}: ${signed(r.mean)} a trade over ${r.n.toLocaleString()} independent events`}>
              <span className="text-ink-400">{REGIME_LABEL[r.key]}</span>
              <span className="relative h-3">
                <span className="absolute left-1/2 top-0 h-full w-px bg-ink-600" />
                <span
                  className="absolute top-0 h-full rounded"
                  style={{
                    left: r.mean >= 0 ? "50%" : `${50 - pct}%`,
                    width: `${pct}%`,
                    background: r.mean >= 0 ? POS : NEG,
                    opacity: r.n >= 10 ? 0.9 : 0.35,
                  }}
                />
              </span>
              <span className="text-right font-mono text-ink-300">{r.n >= 10 ? signed(r.mean) : "too few"}</span>
            </li>
          );
        })}
      </ul>
    </figure>
  );
}

export function ResultEvidence({ metrics, side }: { metrics: PerformanceMetrics; side?: string }) {
  return (
    <div className="ql-surface-subtle space-y-6 px-4 py-4">
      <ReturnPath metrics={metrics} side={side} />
      <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
        <ByYear metrics={metrics} />
        <ByMarket metrics={metrics} />
      </div>
    </div>
  );
}
