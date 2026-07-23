import Link from "next/link";
import { notFound } from "next/navigation";
import { EquitySparkline } from "@/components/EquitySparkline";
import { ScoreSplit } from "@/components/ScoreSplit";
import { api, ApiError } from "@/lib/api";
import {
  badgeClass,
  evaluationStatusLabel,
  shortId,
  statusTone,
} from "@/lib/format";
import type { EquityPoint, PerformanceMetrics, ResearchReport } from "@/lib/types";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ id: string }>;
}

const METRIC_ROWS: { key: keyof PerformanceMetrics; label: string; format: "pct" | "num" | "int" }[] = [
  { key: "total_return", label: "Total return", format: "pct" },
  { key: "cagr", label: "CAGR", format: "pct" },
  { key: "sharpe", label: "Sharpe", format: "num" },
  { key: "sortino", label: "Sortino", format: "num" },
  { key: "max_drawdown", label: "Max drawdown", format: "pct" },
  { key: "win_rate", label: "Win rate", format: "pct" },
  { key: "n_trades", label: "Trades", format: "int" },
  { key: "volatility", label: "Volatility", format: "pct" },
  { key: "benchmark_return", label: "Benchmark return", format: "pct" },
  { key: "excess_return", label: "Excess return", format: "pct" },
];

function formatMetric(value: number, format: "pct" | "num" | "int"): string {
  if (format === "int") return String(Math.round(value));
  if (format === "pct") return `${(value * 100).toFixed(2)}%`;
  return value.toFixed(3);
}

function BulletList({ items, empty }: { items?: string[] | null; empty?: string }) {
  if (!items || items.length === 0) {
    return empty ? <p className="text-sm text-ink-500">{empty}</p> : null;
  }
  return (
    <ul className="space-y-1.5">
      {items.map((item) => (
        <li
          key={item}
          className="text-sm leading-relaxed text-ink-300 before:mr-2 before:text-accent before:content-['›']"
        >
          {item}
        </li>
      ))}
    </ul>
  );
}

function PlanSnapshotBlock({ snapshot }: { snapshot: Record<string, unknown> }) {
  const universe = snapshot.asset_universe;
  const start = snapshot.backtest_start;
  const end = snapshot.backtest_end;
  const hold = snapshot.holding_period;
  const bench = snapshot.benchmark;
  const entry = snapshot.entry_rules as
    | { side?: string; logic?: string; conditions?: unknown[] }
    | undefined;
  const exit = snapshot.exit_rules as
    | { holding_period_days?: number; stop_loss_pct?: number | null }
    | undefined;

  return (
    <div className="space-y-3 text-sm text-ink-300">
      <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-xs text-ink-400">
        {typeof start === "string" && typeof end === "string" ? (
          <span>
            {start} → {end}
          </span>
        ) : null}
        {typeof hold === "number" ? <span>hold {hold}d</span> : null}
        {typeof bench === "string" ? <span>bench {bench}</span> : null}
        {entry?.side ? <span>side {entry.side}</span> : null}
      </div>
      {Array.isArray(universe) ? (
        <p className="font-mono text-xs text-ink-400">
          Universe: {universe.map(String).join(", ")}
        </p>
      ) : null}
      {exit?.holding_period_days != null ? (
        <p className="font-mono text-xs text-ink-400">
          Exit hold {exit.holding_period_days}d
          {exit.stop_loss_pct != null
            ? ` · stop ${(exit.stop_loss_pct * 100).toFixed(1)}%`
            : ""}
        </p>
      ) : null}
      {entry?.conditions && Array.isArray(entry.conditions) ? (
        <ul className="space-y-1 font-mono text-xs">
          {entry.conditions.map((c, i) => {
            const cond = c as {
              feature?: string;
              operator?: string;
              value?: number;
              value_high?: number | null;
            };
            return (
              <li key={i}>
                {cond.feature} {cond.operator} {cond.value}
                {cond.value_high != null ? ` … ${cond.value_high}` : ""}
              </li>
            );
          })}
        </ul>
      ) : null}
    </div>
  );
}

export default async function ReportPage({ params }: PageProps) {
  const { id } = await params;

  let report: ResearchReport;
  try {
    report = await api.getReport(id);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }

  let equityCurve: EquityPoint[] = [];
  let opportunityId: string | null = null;
  let hypothesisTitle: string | null = null;
  let hypothesisStatement: string | null = null;
  let hypothesisRationale: string | null = null;
  let hypothesisConfidence: number | null = null;
  try {
    const artifact = await api.getHypothesisArtifact(report.hypothesis_id);
    equityCurve = artifact.backtest_result?.equity_curve ?? [];
    opportunityId = artifact.opportunity?.opportunity_id ?? null;
    hypothesisTitle = artifact.hypothesis.title;
    hypothesisStatement = artifact.hypothesis.hypothesis_statement;
    hypothesisRationale = artifact.hypothesis.rationale;
    hypothesisConfidence = artifact.hypothesis.confidence;
  } catch {
    /* optional enrichment */
  }

  const metrics = report.metrics;

  return (
    <article className="mx-auto max-w-3xl space-y-10">
      <header className="space-y-3">
        <div className="text-xs text-ink-500">
          <Link href="/" className="hover:text-ink-300">
            Brief
          </Link>
          <span className="mx-2">/</span>
          <Link
            href={`/runs/${report.research_run_id}`}
            className="hover:text-ink-300"
          >
            run {shortId(report.research_run_id)}
          </Link>
          <span className="mx-2">/</span>
          <span className="text-ink-400">report</span>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight text-ink-100">
            {report.title}
          </h1>
          <span
            className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(statusTone(report.status))}`}
          >
            {evaluationStatusLabel(report.status)}
          </span>
        </div>
        {hypothesisConfidence != null || report.validation_score != null ? (
          <ScoreSplit
            confidence={hypothesisConfidence ?? 0}
            validationScore={report.validation_score}
            classification={report.status}
          />
        ) : null}
        <nav className="flex flex-wrap gap-3 text-sm text-ink-400">
          <Link
            href={`/hypotheses/${report.hypothesis_id}`}
            className="text-accent hover:underline"
          >
            Hypothesis
          </Link>
          {opportunityId ? (
            <Link
              href={`/runs/${report.research_run_id}?tab=opportunities`}
              className="hover:text-ink-200"
            >
              Opportunity
            </Link>
          ) : null}
          <Link
            href={`/runs/${report.research_run_id}?tab=anomalies`}
            className="hover:text-ink-200"
          >
            Anomalies
          </Link>
          <Link
            href={`/activity/${report.research_run_id}`}
            className="hover:text-ink-200"
          >
            Activity
          </Link>
        </nav>
      </header>

      {report.research_question ? (
        <section className="space-y-2">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Research Question
          </h2>
          <p className="text-sm leading-relaxed text-ink-200">
            {report.research_question}
          </p>
        </section>
      ) : null}

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Why investigated
        </h2>
        <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-200">
          {report.why_investigated}
        </p>
        {report.triggering_anomaly_summary ? (
          <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-ink-400">
            {report.triggering_anomaly_summary}
          </p>
        ) : null}
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          AI Hypothesis
        </h2>
        {hypothesisTitle ? (
          <p className="text-sm font-medium text-ink-100">{hypothesisTitle}</p>
        ) : null}
        {hypothesisStatement ? (
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-200">
            {hypothesisStatement}
          </p>
        ) : null}
        {hypothesisRationale ? (
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-400">
            {hypothesisRationale}
          </p>
        ) : null}
        {!hypothesisStatement ? (
          <p className="text-sm text-ink-400">
            <Link
              href={`/hypotheses/${report.hypothesis_id}`}
              className="text-accent hover:underline"
            >
              View hypothesis detail
            </Link>
          </p>
        ) : null}
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Experiment Design
        </h2>
        {report.plan_snapshot ? (
          <PlanSnapshotBlock snapshot={report.plan_snapshot} />
        ) : null}
        {report.experiment_design ? (
          <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-ink-300">
            {report.experiment_design}
          </p>
        ) : null}
      </section>

      <section className="space-y-4">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Backtest
        </h2>
        {metrics ? (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[320px] border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-ink-700 text-xs uppercase tracking-wider text-ink-400">
                  <th className="py-2 pr-3 font-medium">Metric</th>
                  <th className="py-2 font-medium">Value</th>
                </tr>
              </thead>
              <tbody>
                {METRIC_ROWS.map(({ key, label, format }) => (
                  <tr key={key} className="border-b border-ink-800 font-mono text-xs">
                    <td className="py-2 pr-3 text-ink-400">{label}</td>
                    <td className="py-2 text-ink-100">
                      {formatMetric(metrics[key], format)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-300">
            {report.backtest_summary}
          </p>
        )}
        {report.benchmark_comparison ? (
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-400">
            {report.benchmark_comparison}
          </p>
        ) : null}
        <EquitySparkline curve={equityCurve} />
      </section>

      <section className="space-y-4">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Critic
        </h2>
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-xs uppercase tracking-wider text-ink-500">
            Final Classification
          </span>
          <span
            className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(statusTone(report.status))}`}
          >
            {evaluationStatusLabel(report.status)}
          </span>
          {report.validation_score != null ? (
            <span className="font-mono text-xs text-ink-400">
              Empirical Validation Score {report.validation_score}/100
            </span>
          ) : null}
        </div>
        {report.classification_rationale ? (
          <div className="space-y-1">
            <h3 className="text-xs uppercase tracking-wider text-ink-500">
              Classification rationale
            </h3>
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-300">
              {report.classification_rationale}
            </p>
          </div>
        ) : null}
        {report.critic_evaluation ? (
          <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-300">
            {report.critic_evaluation}
          </p>
        ) : null}
        <div className="grid gap-6 sm:grid-cols-2">
          <div className="space-y-2">
            <h3 className="text-xs uppercase tracking-wider text-ink-500">
              Strengths
            </h3>
            <BulletList items={report.strengths} />
          </div>
          <div className="space-y-2">
            <h3 className="text-xs uppercase tracking-wider text-ink-500">
              Weaknesses
            </h3>
            <BulletList items={report.weaknesses} />
          </div>
        </div>
        {report.risk_flags && report.risk_flags.length > 0 ? (
          <div className="space-y-2">
            <h3 className="text-xs uppercase tracking-wider text-ink-500">
              Risk flags
            </h3>
            <BulletList items={report.risk_flags} />
          </div>
        ) : report.risks_and_limitations ? (
          <div className="space-y-2">
            <h3 className="text-xs uppercase tracking-wider text-ink-500">
              Risks & limitations
            </h3>
            <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-300">
              {report.risks_and_limitations}
            </p>
          </div>
        ) : null}
        {report.recommended_next_steps && report.recommended_next_steps.length > 0 ? (
          <div className="space-y-2">
            <h3 className="text-xs uppercase tracking-wider text-ink-500">
              Recommended next steps
            </h3>
            <BulletList items={report.recommended_next_steps} />
          </div>
        ) : null}
      </section>

      <section className="space-y-2 border-t border-ink-800 pt-8">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          AI Conclusion
        </h2>
        <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-200">
          {report.final_assessment}
        </p>
      </section>
    </article>
  );
}
