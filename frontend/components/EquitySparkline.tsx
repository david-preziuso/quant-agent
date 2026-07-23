import type { EquityPoint } from "@/lib/types";

interface EquitySparklineProps {
  curve: EquityPoint[];
  className?: string;
  height?: number;
}

/** SVG equity vs benchmark chart — renders only when real equity_curve data exists. */
export function EquitySparkline({
  curve,
  className = "",
  height = 160,
}: EquitySparklineProps) {
  if (!curve || curve.length < 2) {
    return null;
  }

  const width = 640;
  const padX = 8;
  const padY = 12;
  const innerW = width - padX * 2;
  const innerH = height - padY * 2;

  const allVals = curve.flatMap((p) => [p.equity, p.benchmark_equity]);
  const minV = Math.min(...allVals);
  const maxV = Math.max(...allVals);
  const span = maxV - minV || 1;

  const xAt = (i: number) => padX + (i / (curve.length - 1)) * innerW;
  const yAt = (v: number) => padY + innerH - ((v - minV) / span) * innerH;

  const toPath = (key: "equity" | "benchmark_equity") =>
    curve
      .map((p, i) => `${i === 0 ? "M" : "L"} ${xAt(i).toFixed(1)} ${yAt(p[key]).toFixed(1)}`)
      .join(" ");

  const first = curve[0];
  const last = curve[curve.length - 1];

  return (
    <div className={`space-y-2 ${className}`}>
      <div className="flex flex-wrap items-center gap-4 text-[11px] text-ink-400">
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-0.5 w-3 bg-accent" />
          Strategy
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="inline-block h-0.5 w-3 bg-ink-500" />
          Benchmark
        </span>
        <span className="font-mono text-ink-500">
          {first.date} → {last.date}
        </span>
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="w-full max-w-2xl"
        role="img"
        aria-label="Equity curve versus benchmark"
      >
        <path
          d={toPath("benchmark_equity")}
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          className="text-ink-500"
        />
        <path
          d={toPath("equity")}
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          className="text-accent"
        />
      </svg>
    </div>
  );
}
