"use client";

import { useMemo, useState } from "react";
import {
  buildDrawdownSeries,
  filterBarsToCurve,
  findMaxDrawdownEpisode,
  fmtNum,
  fmtPct,
  summarizeMetrics,
} from "@/lib/backtestChart";
import type {
  EquityPoint,
  MarketBarPoint,
  PerformanceMetrics,
  TradeRecord,
} from "@/lib/types";

interface BacktestDashboardProps {
  equityCurve: EquityPoint[];
  trades: TradeRecord[];
  metrics?: PerformanceMetrics | null;
  bars?: MarketBarPoint[];
  symbol?: string | null;
  className?: string;
}

const W = 920;
const PAD_L = 48;
const PAD_R = 16;
const PAD_T = 10;
const PAD_B = 18;

type PaneId = "equity" | "drawdown" | "trades" | "price" | "volume";

function paneHeight(id: PaneId, hasPrice: boolean): number {
  switch (id) {
    case "equity":
      return 150;
    case "drawdown":
      return 72;
    case "trades":
      return 88;
    case "price":
      return hasPrice ? 140 : 0;
    case "volume":
      return hasPrice ? 56 : 0;
  }
}

function xScale(i: number, n: number, innerW: number): number {
  if (n <= 1) return PAD_L;
  return PAD_L + (i / (n - 1)) * innerW;
}

function yScale(v: number, min: number, max: number, top: number, h: number): number {
  const span = max - min || 1;
  return top + PAD_T + (h - PAD_T - PAD_B) - ((v - min) / span) * (h - PAD_T - PAD_B);
}

function linePath(
  values: number[],
  xAt: (i: number) => number,
  yAt: (v: number) => number,
): string {
  return values
    .map((v, i) => `${i === 0 ? "M" : "L"} ${xAt(i).toFixed(1)} ${yAt(v).toFixed(1)}`)
    .join(" ");
}

function areaPath(
  values: number[],
  baseline: number,
  xAt: (i: number) => number,
  yAt: (v: number) => number,
): string {
  if (!values.length) return "";
  const top = values
    .map((v, i) => `${i === 0 ? "M" : "L"} ${xAt(i).toFixed(1)} ${yAt(v).toFixed(1)}`)
    .join(" ");
  const lastX = xAt(values.length - 1).toFixed(1);
  const firstX = xAt(0).toFixed(1);
  const baseY = yAt(baseline).toFixed(1);
  return `${top} L ${lastX} ${baseY} L ${firstX} ${baseY} Z`;
}

function nearestIndex(curve: EquityPoint[], date: string): number {
  let best = 0;
  let bestDist = Infinity;
  const t = Date.parse(date);
  for (let i = 0; i < curve.length; i++) {
    const d = Math.abs(Date.parse(curve[i].date) - t);
    if (d < bestDist) {
      bestDist = d;
      best = i;
    }
  }
  return best;
}

function triangle(
  cx: number,
  cy: number,
  up: boolean,
  size = 5,
): string {
  if (up) {
    return `${cx},${cy - size} ${cx - size},${cy + size} ${cx + size},${cy + size}`;
  }
  return `${cx},${cy + size} ${cx - size},${cy - size} ${cx + size},${cy - size}`;
}

export function BacktestDashboard({
  equityCurve,
  trades,
  metrics,
  bars = [],
  symbol,
  className = "",
}: BacktestDashboardProps) {
  const [hover, setHover] = useState<number | null>(null);

  const curve = equityCurve;
  const drawdowns = useMemo(() => buildDrawdownSeries(curve), [curve]);
  const episode = useMemo(() => findMaxDrawdownEpisode(curve), [curve]);
  const chips = useMemo(
    () => summarizeMetrics(metrics, trades, episode),
    [metrics, trades, episode],
  );
  const priceBars = useMemo(
    () => filterBarsToCurve(bars, curve),
    [bars, curve],
  );
  const hasPrice = priceBars.length > 1;

  const panes = useMemo(() => {
    const ids: PaneId[] = ["equity", "drawdown", "trades"];
    if (hasPrice) {
      ids.push("price", "volume");
    }
    let y = 0;
    return ids.map((id) => {
      const h = paneHeight(id, hasPrice);
      const top = y;
      y += h;
      return { id, top, h };
    });
  }, [hasPrice]);

  const totalH = panes.reduce((a, p) => a + p.h, 0);
  const innerW = W - PAD_L - PAD_R;
  const n = curve.length;
  const xAt = (i: number) => xScale(i, n, innerW);

  const equityVals = curve.map((p) => p.equity);
  const benchVals = curve.map((p) => p.benchmark_equity);
  const allEq = [...equityVals, ...benchVals];
  const eqMin = Math.min(...allEq);
  const eqMax = Math.max(...allEq);
  const eqPad = (eqMax - eqMin) * 0.06 || 0.02;
  const eqY = (v: number, top: number, h: number) =>
    yScale(v, eqMin - eqPad, eqMax + eqPad, top, h);

  const ddVals = drawdowns.map((d) => d.drawdown);
  const ddMin = Math.min(0, ...ddVals);
  const ddY = (v: number, top: number, h: number) =>
    yScale(v, ddMin * 1.1, 0.002, top, h);

  const tradeRets = trades.map((t) => t.return_pct);
  const trMin = tradeRets.length ? Math.min(0, ...tradeRets) : -0.05;
  const trMax = tradeRets.length ? Math.max(0, ...tradeRets) : 0.05;
  const trPad = (trMax - trMin) * 0.15 || 0.02;
  const trY = (v: number, top: number, h: number) =>
    yScale(v, trMin - trPad, trMax + trPad, top, h);

  const closes = priceBars.map((b) => b.close);
  const highs = priceBars.map((b) => b.high);
  const lows = priceBars.map((b) => b.low);
  const pxMin = hasPrice ? Math.min(...lows) : 0;
  const pxMax = hasPrice ? Math.max(...highs) : 1;
  const pxPad = (pxMax - pxMin) * 0.06 || 1;
  const barIndexByDate = useMemo(() => {
    const m = new Map<string, number>();
    priceBars.forEach((b, i) => m.set(b.date, i));
    return m;
  }, [priceBars]);
  const pxX = (i: number) => xScale(i, priceBars.length, innerW);
  const pxY = (v: number, top: number, h: number) =>
    yScale(v, pxMin - pxPad, pxMax + pxPad, top, h);

  const volumes = priceBars.map((b) => b.volume);
  const volMax = hasPrice ? Math.max(...volumes, 1) : 1;

  const onMove = (clientX: number, rect: DOMRect) => {
    const x = ((clientX - rect.left) / rect.width) * W;
    const i = Math.round(((x - PAD_L) / innerW) * (n - 1));
    setHover(Math.max(0, Math.min(n - 1, i)));
  };

  if (n < 2) {
    return (
      <p className="text-sm text-ink-500">
        Equity curve not available for this experiment.
      </p>
    );
  }

  const equityPane = panes.find((p) => p.id === "equity")!;
  const ddPane = panes.find((p) => p.id === "drawdown")!;
  const tradePane = panes.find((p) => p.id === "trades")!;
  const pricePane = panes.find((p) => p.id === "price");
  const volumePane = panes.find((p) => p.id === "volume");

  const hi = hover ?? n - 1;
  const tip = curve[hi];
  const tipDd = drawdowns[hi];

  return (
    <div className={`space-y-4 ${className}`}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="space-y-1">
          <h3 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Empirical path
          </h3>
          <p className="font-mono text-[11px] text-ink-500">
            {curve[0].date} → {curve[n - 1].date}
            {symbol ? ` · ${symbol}` : ""}
            {metrics ? ` · ${metrics.n_trades} trades` : ""}
          </p>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-ink-400">
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-3 bg-accent" />
            Strategy
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-3 bg-ink-500" />
            Benchmark
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="text-accent">▲</span>
            Win
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="text-red-400">▼</span>
            Loss
          </span>
        </div>
      </div>

      <dl className="grid grid-cols-3 gap-x-3 gap-y-3 sm:grid-cols-4 md:grid-cols-6">
        {chips.map((c) => (
          <div key={c.label} className="min-w-0">
            <dt className="text-[10px] uppercase tracking-wider text-ink-500">
              {c.label}
            </dt>
            <dd
              className={`truncate font-mono text-sm ${c.tone ?? "text-ink-100"}`}
            >
              {c.value}
            </dd>
          </div>
        ))}
      </dl>

      <div
        className="relative w-full select-none"
        onMouseLeave={() => setHover(null)}
        onMouseMove={(e) => onMove(e.clientX, e.currentTarget.getBoundingClientRect())}
        onTouchStart={(e) => {
          const t = e.touches[0];
          if (t) onMove(t.clientX, e.currentTarget.getBoundingClientRect());
        }}
        onTouchMove={(e) => {
          const t = e.touches[0];
          if (t) onMove(t.clientX, e.currentTarget.getBoundingClientRect());
        }}
      >
        <svg
          viewBox={`0 0 ${W} ${totalH}`}
          className="w-full"
          role="img"
          aria-label="Backtest equity, drawdown, trades, and price"
        >
          {/* Equity */}
          <g>
            <text
              x={PAD_L}
              y={equityPane.top + 12}
              className="fill-ink-500"
              style={{ fontSize: 10 }}
            >
              Equity
            </text>
            {episode ? (
              <rect
                x={xAt(episode.peakIndex)}
                y={equityPane.top + PAD_T}
                width={Math.max(
                  1,
                  xAt(episode.recoveryIndex ?? n - 1) - xAt(episode.peakIndex),
                )}
                height={equityPane.h - PAD_T - PAD_B}
                fill="rgb(248 113 113 / 0.08)"
              />
            ) : null}
            <path
              d={linePath(benchVals, xAt, (v) =>
                eqY(v, equityPane.top, equityPane.h),
              )}
              fill="none"
              stroke="#64748b"
              strokeWidth="1.25"
            />
            <path
              d={linePath(equityVals, xAt, (v) =>
                eqY(v, equityPane.top, equityPane.h),
              )}
              fill="none"
              stroke="#2dd4bf"
              strokeWidth="2"
            />
            {episode ? (
              <>
                <line
                  x1={xAt(episode.peakIndex)}
                  x2={xAt(episode.troughIndex)}
                  y1={eqY(
                    curve[episode.peakIndex].equity,
                    equityPane.top,
                    equityPane.h,
                  )}
                  y2={eqY(
                    curve[episode.peakIndex].equity,
                    equityPane.top,
                    equityPane.h,
                  )}
                  stroke="rgb(248 113 113 / 0.55)"
                  strokeWidth="1"
                  strokeDasharray="3 3"
                />
                <circle
                  cx={xAt(episode.troughIndex)}
                  cy={eqY(
                    curve[episode.troughIndex].equity,
                    equityPane.top,
                    equityPane.h,
                  )}
                  r="3.5"
                  fill="#f87171"
                />
              </>
            ) : null}
            <text
              x={W - PAD_R}
              y={equityPane.top + 12}
              textAnchor="end"
              className="fill-ink-400"
              style={{ fontSize: 10, fontFamily: "ui-monospace, monospace" }}
            >
              {`peak ${fmtNum(eqMax, 3)} · final ${fmtNum(equityVals[n - 1], 3)} · max DD ${fmtPct(episode?.depth ?? metrics?.max_drawdown ?? 0)}`}
            </text>
          </g>

          {/* Drawdown */}
          <g>
            <text
              x={PAD_L}
              y={ddPane.top + 12}
              className="fill-ink-500"
              style={{ fontSize: 10 }}
            >
              Drawdown
            </text>
            <path
              d={areaPath(
                ddVals,
                0,
                xAt,
                (v) => ddY(v, ddPane.top, ddPane.h),
              )}
              fill="rgb(248 113 113 / 0.22)"
            />
            <path
              d={linePath(ddVals, xAt, (v) => ddY(v, ddPane.top, ddPane.h))}
              fill="none"
              stroke="#f87171"
              strokeWidth="1.25"
            />
            <line
              x1={PAD_L}
              x2={W - PAD_R}
              y1={ddY(0, ddPane.top, ddPane.h)}
              y2={ddY(0, ddPane.top, ddPane.h)}
              stroke="#334155"
              strokeWidth="1"
            />
          </g>

          {/* Trade PnL */}
          <g>
            <text
              x={PAD_L}
              y={tradePane.top + 12}
              className="fill-ink-500"
              style={{ fontSize: 10 }}
            >
              Trade PnL
            </text>
            <line
              x1={PAD_L}
              x2={W - PAD_R}
              y1={trY(0, tradePane.top, tradePane.h)}
              y2={trY(0, tradePane.top, tradePane.h)}
              stroke="#334155"
              strokeWidth="1"
            />
            {trades.map((t, idx) => {
              const i = nearestIndex(curve, t.exit_date);
              const cx = xAt(i);
              const cy = trY(t.return_pct, tradePane.top, tradePane.h);
              const win = t.return_pct >= 0;
              return (
                <polygon
                  key={`${t.symbol}-${t.entry_date}-${idx}`}
                  points={triangle(cx, cy, win)}
                  fill={win ? "#2dd4bf" : "#f87171"}
                  opacity="0.9"
                />
              );
            })}
          </g>

          {/* Price */}
          {pricePane && hasPrice ? (
            <g>
              <text
                x={PAD_L}
                y={pricePane.top + 12}
                className="fill-ink-500"
                style={{ fontSize: 10 }}
              >
                {`Price · ${symbol ?? ""}`}
              </text>
              <path
                d={linePath(closes, pxX, (v) =>
                  pxY(v, pricePane.top, pricePane.h),
                )}
                fill="none"
                stroke="#94a3b8"
                strokeWidth="1.35"
              />
              {trades
                .filter((t) => !symbol || t.symbol === symbol)
                .map((t, idx) => {
                  const entryI = barIndexByDate.get(t.entry_date);
                  const exitI = barIndexByDate.get(t.exit_date);
                  const win = t.return_pct >= 0;
                  return (
                    <g key={`px-${t.symbol}-${t.entry_date}-${idx}`}>
                      {entryI != null ? (
                        <polygon
                          points={triangle(
                            pxX(entryI),
                            pxY(priceBars[entryI].low, pricePane.top, pricePane.h) + 6,
                            true,
                            4,
                          )}
                          fill="#2dd4bf"
                        />
                      ) : null}
                      {exitI != null ? (
                        <polygon
                          points={triangle(
                            pxX(exitI),
                            pxY(priceBars[exitI].high, pricePane.top, pricePane.h) - 6,
                            false,
                            4,
                          )}
                          fill={win ? "#2dd4bf" : "#f87171"}
                        />
                      ) : null}
                    </g>
                  );
                })}
            </g>
          ) : null}

          {/* Volume */}
          {volumePane && hasPrice ? (
            <g>
              <text
                x={PAD_L}
                y={volumePane.top + 12}
                className="fill-ink-500"
                style={{ fontSize: 10 }}
              >
                Volume
              </text>
              {priceBars.map((b, i) => {
                const up = b.close >= b.open;
                const barW = Math.max(1, innerW / priceBars.length - 0.5);
                const h =
                  ((b.volume / volMax) *
                    (volumePane.h - PAD_T - PAD_B) *
                    0.9) ||
                  0;
                const y = volumePane.top + volumePane.h - PAD_B - h;
                return (
                  <rect
                    key={`vol-${b.date}`}
                    x={pxX(i) - barW / 2}
                    y={y}
                    width={barW}
                    height={h}
                    fill={up ? "rgb(45 212 191 / 0.45)" : "rgb(248 113 113 / 0.4)"}
                  />
                );
              })}
            </g>
          ) : null}

          {/* Crosshair */}
          {hover != null ? (
            <line
              x1={xAt(hover)}
              x2={xAt(hover)}
              y1={0}
              y2={totalH}
              stroke="#94a3b8"
              strokeWidth="1"
              strokeDasharray="3 4"
              opacity="0.55"
            />
          ) : null}

          {/* Pane separators */}
          {panes.slice(1).map((p) => (
            <line
              key={`sep-${p.id}`}
              x1={PAD_L}
              x2={W - PAD_R}
              y1={p.top}
              y2={p.top}
              stroke="#1a2330"
              strokeWidth="1"
            />
          ))}
        </svg>

        {hover != null ? (
          <div className="pointer-events-none absolute left-0 top-0 z-10 ml-2 mt-2 rounded border border-ink-700 bg-ink-950/95 px-2.5 py-1.5 font-mono text-[10px] text-ink-300 shadow-lg backdrop-blur">
            <div className="text-ink-400">{tip.date}</div>
            <div>
              Equity{" "}
              <span className="text-accent">{fmtNum(tip.equity, 4)}</span>
              {" · "}
              Bench{" "}
              <span className="text-ink-200">
                {fmtNum(tip.benchmark_equity, 4)}
              </span>
            </div>
            <div className="text-red-300">
              DD {fmtPct(tipDd.drawdown)}
            </div>
          </div>
        ) : null}
      </div>

      {trades.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-ink-700 text-[10px] uppercase tracking-wider text-ink-500">
                <th className="py-2 pr-3 font-medium">Symbol</th>
                <th className="py-2 pr-3 font-medium">Side</th>
                <th className="py-2 pr-3 font-medium">Entry</th>
                <th className="py-2 pr-3 font-medium">Exit</th>
                <th className="py-2 pr-3 font-medium">Return</th>
                <th className="py-2 font-medium">Cost</th>
              </tr>
            </thead>
            <tbody>
              {trades.slice(0, 12).map((t, i) => (
                <tr
                  key={`${t.symbol}-${t.entry_date}-${i}`}
                  className="border-b border-ink-800/80 font-mono text-xs"
                >
                  <td className="py-1.5 pr-3 text-accent">{t.symbol}</td>
                  <td className="py-1.5 pr-3 text-ink-400">{t.side}</td>
                  <td className="py-1.5 pr-3 text-ink-300">
                    {t.entry_date} @ {fmtNum(t.entry_price, 2)}
                  </td>
                  <td className="py-1.5 pr-3 text-ink-300">
                    {t.exit_date} @ {fmtNum(t.exit_price, 2)}
                  </td>
                  <td
                    className={`py-1.5 pr-3 ${
                      t.return_pct >= 0 ? "text-accent" : "text-red-300"
                    }`}
                  >
                    {fmtPct(t.return_pct)}
                  </td>
                  <td className="py-1.5 text-ink-500">{t.cost_bps} bps</td>
                </tr>
              ))}
            </tbody>
          </table>
          {trades.length > 12 ? (
            <p className="mt-2 font-mono text-[11px] text-ink-500">
              Showing 12 of {trades.length} trades
            </p>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
