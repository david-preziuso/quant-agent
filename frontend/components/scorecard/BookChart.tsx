"use client";

import { useState } from "react";
import { fmtPct } from "@/lib/backtestChart";
import type { PaperPoint } from "@/lib/types";

/* The book against SPY and the random control, and the book's drawdown on its
 * own axis below. Hues are checked for colour-blind separation on this surface;
 * every line is also named in the legend, the tooltip and the table. */

const SERIES = [
  { key: "value", label: "Paper book", color: "#9b7af0" },
  { key: "spy", label: "SPY", color: "#0891b2" },
  { key: "control", label: "Random control", color: "#d97706" },
] as const;
const GRID = "#243041";
const BASE = "#334155";
const MUTED = "#64748b";

const W = 960;
const L = 64;
const R = 16;
const IW = W - L - R;

function usd(x: number): string {
  return `$${Math.round(x).toLocaleString("en-US")}`;
}

function signed(x: number): string {
  return `${x >= 0 ? "+" : ""}${fmtPct(x)}`;
}

export function BookChart({ points, capital }: { points: PaperPoint[]; capital: number }) {
  const [hover, setHover] = useState<number | null>(null);
  if (points.length < 2) return null;

  const n = points.length;
  const x = (i: number) => L + (i / (n - 1)) * IW;
  const all = points.flatMap((p) => [p.value, p.spy, p.control, capital]);
  const pad = (Math.max(...all) - Math.min(...all) || capital * 0.01) * 0.08;
  const lo = Math.min(...all) - pad;
  const hi = Math.max(...all) + pad;
  const H = 260;
  const T = 12;
  const IH = H - T - 28;
  const y = (v: number) => T + ((hi - v) / (hi - lo)) * IH;
  const DH = 96;
  const worst = Math.min(...points.map((p) => p.drawdown), -0.001);
  const dy = (v: number) => 10 + (v / worst) * (DH - 20);
  const path = (get: (p: PaperPoint) => number) =>
    points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${get(p).toFixed(1)}`).join("");
  const gap = (hi - lo) * 0.12;
  const ticks = [lo + pad, capital, hi - pad].filter(
    (v, i) => i === 1 || Math.abs(v - capital) > gap,
  );
  const dates = Array.from(new Set([0, Math.floor((n - 1) / 2), n - 1]));
  const h = hover != null ? points[hover] : null;

  function onMove(e: React.PointerEvent<SVGRectElement>) {
    const box = e.currentTarget.getBoundingClientRect();
    const i = Math.round(((e.clientX - box.left) / box.width) * (n - 1));
    setHover(Math.max(0, Math.min(n - 1, i)));
  }

  function onKey(e: React.KeyboardEvent) {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    setHover((i) => Math.max(0, Math.min(n - 1, (i ?? n - 1) + step)));
  }

  const hit = (height: number) => (
    <rect
      x={L}
      y={0}
      width={IW}
      height={height}
      fill="transparent"
      onPointerMove={onMove}
      onPointerLeave={() => setHover(null)}
    />
  );

  return (
    <figure className="ql-surface space-y-3 px-4 py-4">
      <figcaption className="flex flex-wrap items-center gap-x-5 gap-y-1 text-xs text-ink-300">
        {SERIES.map((s) => (
          <span key={s.key} className="inline-flex items-center gap-2">
            <span className="h-0.5 w-4 rounded" style={{ background: s.color }} />
            {s.label}
          </span>
        ))}
        <span className="text-ink-500">value of {usd(capital)}, daily closes</span>
      </figcaption>
      <div
        className="ql-focus relative rounded-sm"
        tabIndex={0}
        role="group"
        aria-label="Book value chart. Use the left and right arrow keys to read each day."
        onKeyDown={onKey}
        onBlur={() => setHover(null)}
      >
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="w-full"
          role="img"
          aria-label={SERIES.map((s) => `${s.label} ${usd(points[n - 1][s.key])}`).join(", ")}
        >
          {ticks.map((v) => (
            <g key={v}>
              <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={v === capital ? BASE : GRID} />
              <text x={L - 8} y={y(v) + 4} textAnchor="end" className="fill-ink-500 font-mono text-[11px]">
                {usd(v)}
              </text>
            </g>
          ))}
          {dates.map((i) => (
            <text
              key={i}
              x={x(i)}
              y={H - 8}
              textAnchor={i === 0 ? "start" : i === n - 1 ? "end" : "middle"}
              className="fill-ink-500 font-mono text-[11px]"
            >
              {points[i].date}
            </text>
          ))}
          {[...SERIES].reverse().map((s) => (
            <path
              key={s.key}
              d={path((p) => y(p[s.key]))}
              fill="none"
              stroke={s.color}
              strokeWidth={2}
              strokeLinejoin="round"
            />
          ))}
          {h != null && hover != null ? (
            <g>
              <line x1={x(hover)} x2={x(hover)} y1={T} y2={T + IH} stroke={MUTED} />
              {SERIES.map((s) => (
                <circle key={s.key} cx={x(hover)} cy={y(h[s.key])} r={4} fill={s.color} stroke="#111821" strokeWidth={2} />
              ))}
            </g>
          ) : null}
          {hit(H)}
        </svg>
        <div className="mt-2 text-[11px] uppercase tracking-[0.1em] text-ink-500">
          Paper book drawdown from its peak
        </div>
        <svg viewBox={`0 0 ${W} ${DH}`} className="w-full" role="img" aria-label={`Largest drawdown ${fmtPct(worst)}`}>
          {[0, worst].map((v) => (
            <g key={v}>
              <line x1={L} x2={W - R} y1={dy(v)} y2={dy(v)} stroke={v === 0 ? BASE : GRID} />
              <text x={L - 8} y={dy(v) + 4} textAnchor="end" className="fill-ink-500 font-mono text-[11px]">
                {fmtPct(v, 1)}
              </text>
            </g>
          ))}
          <path d={`${path((p) => dy(p.drawdown))}L${x(n - 1)},${dy(0)}L${x(0)},${dy(0)}Z`} fill={SERIES[0].color} opacity={0.15} />
          <path d={path((p) => dy(p.drawdown))} fill="none" stroke={SERIES[0].color} strokeWidth={2} />
          {hover != null ? <line x1={x(hover)} x2={x(hover)} y1={0} y2={DH} stroke={MUTED} /> : null}
          {hit(DH)}
        </svg>
        {h != null && hover != null ? (
          <div
            className={`pointer-events-none absolute top-2 z-10 whitespace-nowrap rounded border border-ink-700 bg-ink-950/95 px-3 py-2 font-mono text-[11px] text-ink-300 shadow ${
              hover > n / 2 ? "-translate-x-full" : ""
            }`}
            style={{ left: `calc(${(x(hover) / W) * 100}% + ${hover > n / 2 ? -10 : 10}px)` }}
          >
            <div className="mb-1 text-ink-500">{h.date}</div>
            {SERIES.map((s) => (
              <div key={s.key} className="flex items-center gap-2">
                <span className="h-0.5 w-3 rounded" style={{ background: s.color }} />
                <span className="text-ink-100">{usd(h[s.key])}</span>
                <span className="text-ink-500">{s.label}</span>
              </div>
            ))}
            <div className="mt-1 text-ink-500">
              day {signed(h.daily_return)} · drawdown {fmtPct(h.drawdown)} · {fmtPct(h.invested, 0)} invested
            </div>
          </div>
        ) : null}
      </div>
      <details className="text-xs text-ink-400">
        <summary className="ql-focus cursor-pointer rounded-sm hover:text-ink-100">Daily values as a table</summary>
        <div className="mt-2 max-h-72 overflow-auto rounded border border-ink-800">
          <table className="w-full min-w-[560px] text-left font-mono text-[11px]">
            <thead className="sticky top-0 bg-ink-900 text-ink-500">
              <tr>
                {["Date", "Paper book", "Day", "Drawdown", "SPY", "Random control"].map((c) => (
                  <th key={c} className="px-3 py-1.5 font-normal">{c}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...points].reverse().map((p) => (
                <tr key={p.date} className="border-t border-ink-800">
                  <td className="px-3 py-1">{p.date}</td>
                  <td className="px-3 py-1 text-ink-100">{usd(p.value)}</td>
                  <td className="px-3 py-1">{signed(p.daily_return)}</td>
                  <td className="px-3 py-1">{fmtPct(p.drawdown)}</td>
                  <td className="px-3 py-1">{usd(p.spy)}</td>
                  <td className="px-3 py-1">{usd(p.control)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
