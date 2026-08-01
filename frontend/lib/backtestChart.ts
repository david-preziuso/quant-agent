import type {
  EquityPoint,
  MarketBarPoint,
  PerformanceMetrics,
  TradeRecord,
} from "./types";

export interface DrawdownPoint {
  date: string;
  drawdown: number;
  equity: number;
  peak: number;
}

export interface MaxDrawdownEpisode {
  peakIndex: number;
  troughIndex: number;
  recoveryIndex: number | null;
  peakDate: string;
  troughDate: string;
  recoveryDate: string | null;
  depth: number;
  durationDays: number;
}

export interface TradeStats {
  nTrades: number;
  winRate: number;
  bestTrade: number;
  worstTrade: number;
  avgTrade: number;
  profitFactor: number;
  expectancy: number;
  avgDurationDays: number;
  maxDurationDays: number;
}

export function buildDrawdownSeries(curve: EquityPoint[]): DrawdownPoint[] {
  let peak = -Infinity;
  return curve.map((p) => {
    peak = Math.max(peak, p.equity);
    const drawdown = peak > 0 ? p.equity / peak - 1 : 0;
    return { date: p.date, drawdown, equity: p.equity, peak };
  });
}

export function findMaxDrawdownEpisode(
  curve: EquityPoint[],
): MaxDrawdownEpisode | null {
  if (curve.length < 2) return null;
  let peak = curve[0].equity;
  let peakIdx = 0;
  let best: MaxDrawdownEpisode | null = null;

  for (let i = 0; i < curve.length; i++) {
    const eq = curve[i].equity;
    if (eq >= peak) {
      peak = eq;
      peakIdx = i;
    }
    const dd = peak > 0 ? eq / peak - 1 : 0;
    if (!best || dd < best.depth) {
      best = {
        peakIndex: peakIdx,
        troughIndex: i,
        recoveryIndex: null,
        peakDate: curve[peakIdx].date,
        troughDate: curve[i].date,
        recoveryDate: null,
        depth: dd,
        durationDays: 0,
      };
    }
  }

  if (!best) return null;

  const recoveryPeak = curve[best.peakIndex].equity;
  for (let i = best.troughIndex; i < curve.length; i++) {
    if (curve[i].equity >= recoveryPeak) {
      best.recoveryIndex = i;
      best.recoveryDate = curve[i].date;
      break;
    }
  }

  const endIdx = best.recoveryIndex ?? curve.length - 1;
  const startMs = Date.parse(best.peakDate);
  const endMs = Date.parse(curve[endIdx].date);
  best.durationDays =
    Number.isFinite(startMs) && Number.isFinite(endMs)
      ? Math.max(0, Math.round((endMs - startMs) / 86_400_000))
      : Math.max(0, endIdx - best.peakIndex);

  return best;
}

export function computeTradeStats(trades: TradeRecord[]): TradeStats {
  const n = trades.length;
  if (n === 0) {
    return {
      nTrades: 0,
      winRate: 0,
      bestTrade: 0,
      worstTrade: 0,
      avgTrade: 0,
      profitFactor: 0,
      expectancy: 0,
      avgDurationDays: 0,
      maxDurationDays: 0,
    };
  }

  const rets = trades.map((t) => t.return_pct);
  const wins = rets.filter((r) => r > 0);
  const losses = rets.filter((r) => r < 0);
  const grossWin = wins.reduce((a, b) => a + b, 0);
  const grossLoss = Math.abs(losses.reduce((a, b) => a + b, 0));
  const durations = trades.map((t) => {
    const a = Date.parse(t.entry_date);
    const b = Date.parse(t.exit_date);
    if (!Number.isFinite(a) || !Number.isFinite(b)) return 0;
    return Math.max(0, Math.round((b - a) / 86_400_000));
  });

  return {
    nTrades: n,
    winRate: wins.length / n,
    bestTrade: Math.max(...rets),
    worstTrade: Math.min(...rets),
    avgTrade: rets.reduce((a, b) => a + b, 0) / n,
    profitFactor: grossLoss > 0 ? grossWin / grossLoss : grossWin > 0 ? Infinity : 0,
    expectancy: rets.reduce((a, b) => a + b, 0) / n,
    avgDurationDays: durations.reduce((a, b) => a + b, 0) / n,
    maxDurationDays: Math.max(...durations),
  };
}

/** Prefer the most-traded symbol; fall back to first universe ticker. */
export function primaryBacktestSymbol(
  trades: TradeRecord[],
  universe?: string[] | null,
): string | null {
  if (trades.length > 0) {
    const counts = new Map<string, number>();
    for (const t of trades) {
      counts.set(t.symbol, (counts.get(t.symbol) ?? 0) + 1);
    }
    let best = trades[0].symbol;
    let bestN = 0;
    for (const [sym, n] of counts) {
      if (n > bestN) {
        best = sym;
        bestN = n;
      }
    }
    return best;
  }
  return universe?.[0] ?? null;
}

export function filterBarsToCurve(
  bars: MarketBarPoint[],
  curve: EquityPoint[],
): MarketBarPoint[] {
  if (!bars.length || !curve.length) return [];
  const start = curve[0].date;
  const end = curve[curve.length - 1].date;
  return bars.filter((b) => b.date >= start && b.date <= end);
}

export function fmtPct(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return "—";
  return `${(value * 100).toFixed(digits)}%`;
}

export function fmtNum(value: number, digits = 2): string {
  if (!Number.isFinite(value)) return "—";
  if (value === Infinity) return "∞";
  return value.toFixed(digits);
}

export function metricChipClass(value: number, invert = false): string {
  const good = invert ? value < 0 : value > 0;
  const bad = invert ? value > 0 : value < 0;
  if (good) return "text-accent";
  if (bad) return "text-red-300";
  return "text-ink-200";
}

export function summarizeMetrics(
  metrics: PerformanceMetrics | null | undefined,
  trades: TradeRecord[],
  episode: MaxDrawdownEpisode | null,
): { label: string; value: string; tone?: string }[] {
  const stats = computeTradeStats(trades);
  return [
    {
      label: "Return",
      value: fmtPct(metrics?.total_return ?? 0),
      tone: metricChipClass(metrics?.total_return ?? 0),
    },
    {
      label: "Excess",
      value: fmtPct(metrics?.excess_return ?? 0),
      tone: metricChipClass(metrics?.excess_return ?? 0),
    },
    {
      label: "Sharpe",
      value: fmtNum(metrics?.sharpe ?? 0, 2),
      tone: metricChipClass(metrics?.sharpe ?? 0),
    },
    {
      label: "Max DD",
      value: fmtPct(metrics?.max_drawdown ?? episode?.depth ?? 0),
      tone: "text-red-300",
    },
    {
      label: "DD days",
      value: String(episode?.durationDays ?? "—"),
    },
    {
      label: "Trades",
      value: String(stats.nTrades),
    },
    {
      label: "Win rate",
      value: fmtPct(stats.winRate, 1),
    },
    {
      label: "Best",
      value: fmtPct(stats.bestTrade),
      tone: metricChipClass(stats.bestTrade),
    },
    {
      label: "Worst",
      value: fmtPct(stats.worstTrade),
      tone: metricChipClass(stats.worstTrade),
    },
    {
      label: "Avg trade",
      value: fmtPct(stats.avgTrade),
      tone: metricChipClass(stats.avgTrade),
    },
    {
      label: "Profit factor",
      value: fmtNum(stats.profitFactor, 2),
    },
    {
      label: "Avg hold",
      value: `${fmtNum(stats.avgDurationDays, 0)}d`,
    },
  ];
}
