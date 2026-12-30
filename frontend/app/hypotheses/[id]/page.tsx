import Link from "next/link";
import { notFound } from "next/navigation";
import { AnomalyTable } from "@/components/AnomalyTable";
import { BacktestDashboard } from "@/components/BacktestDashboard";
import { HypothesisPipeline } from "@/components/HypothesisPipeline";
import { OpportunityCard } from "@/components/OpportunityCard";
import { ReviewActions } from "@/components/ReviewActions";
import { ResultEvidence } from "@/components/ResultEvidence";
import { ScoreSplit } from "@/components/ScoreSplit";
import { SectorComparison } from "@/components/SectorComparison";
import { TradingCosts } from "@/components/TradingCosts";
import { api, ApiError } from "@/lib/api";
import { primaryBacktestSymbol } from "@/lib/backtestChart";
import { shortId } from "@/lib/format";
import type { MarketBarPoint, ResearchPlan } from "@/lib/types";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ id: string }>;
}

function PlanReadable({ plan }: { plan: ResearchPlan }) {
  return (
    <div className="space-y-4 text-sm text-ink-300">
      <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-xs text-ink-400">
        <span>
          {plan.backtest_start} → {plan.backtest_end}
        </span>
        <span>hold {plan.holding_period}d</span>
        <span>bench {plan.benchmark}</span>
        <span>
          {plan.cost_model === "REALISTIC"
            ? `realistic costs (≥ ${plan.transaction_cost_bps} bps a side)`
            : `${plan.transaction_cost_bps} bps a side`}
        </span>
      </div>
      <div>
        <h3 className="mb-1 text-xs uppercase tracking-wider text-ink-500">
          Entry ({plan.entry_rules.side}, {plan.entry_rules.logic})
        </h3>
        <ul className="space-y-1 font-mono text-xs">
          {plan.entry_rules.conditions.map((c, i) => (
            <li key={`entry-${i}`}>
              {c.feature} {c.operator} {c.value}
              {c.value_high != null ? ` … ${c.value_high}` : ""}
            </li>
          ))}
        </ul>
      </div>
      <div>
        <h3 className="mb-1 text-xs uppercase tracking-wider text-ink-500">
          Exit (hold {plan.exit_rules.holding_period_days}d)
        </h3>
        <ul className="space-y-1 font-mono text-xs text-ink-400">
          {plan.exit_rules.stop_loss_pct != null ? (
            <li>stop loss {(plan.exit_rules.stop_loss_pct * 100).toFixed(1)}%</li>
          ) : null}
          {plan.exit_rules.take_profit_pct != null ? (
            <li>
              take profit {(plan.exit_rules.take_profit_pct * 100).toFixed(1)}%
            </li>
          ) : null}
          {plan.exit_rules.conditions.map((c, i) => (
            <li key={`exit-${i}`}>
              {c.feature} {c.operator} {c.value}
            </li>
          ))}
        </ul>
      </div>
      <p className="font-mono text-xs text-ink-400">
        Universe: {plan.asset_universe.join(", ")}
      </p>
    </div>
  );
}

export default async function HypothesisDetailPage({ params }: PageProps) {
  const { id } = await params;

  let artifact;
  try {
    artifact = await api.getHypothesisArtifact(id);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }

  const { hypothesis, opportunity, anomalies, plan, evaluation, report_id } =
    artifact;

  const backtest = artifact.backtest_result;
  const chartSymbol = backtest
    ? primaryBacktestSymbol(
        backtest.trades,
        plan?.asset_universe ?? hypothesis.asset_universe,
      )
    : null;
  let bars: MarketBarPoint[] = [];
  if (backtest && chartSymbol && backtest.equity_curve.length >= 2) {
    try {
      const series = await api.getMarketBars({
        symbol: chartSymbol,
        start: backtest.equity_curve[0].date,
        end: backtest.equity_curve[backtest.equity_curve.length - 1].date,
      });
      bars = series.bars;
    } catch {
      /* optional */
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-8">
      <div className="space-y-3">
        <div className="text-xs text-ink-500">
          <Link href="/" className="hover:text-ink-300">
            Overview
          </Link>
          <span className="mx-2">/</span>
          <span className="font-mono text-ink-400">
            hypotheses/{shortId(id)}
          </span>
        </div>
        <h1 className="text-2xl font-semibold tracking-tight text-ink-100">
          {hypothesis.title}
        </h1>
        <div className="flex flex-wrap items-center gap-3">
          <span className="font-mono text-xs text-ink-400">
            {hypothesis.hypothesis_type}
          </span>
          <span className="font-mono text-xs text-ink-400">
            hold {hypothesis.holding_period}d
          </span>
          <span className="font-mono text-xs text-ink-400">
            bench {hypothesis.benchmark}
          </span>
        </div>
        {report_id ? (
          <Link
            href={`/reports/${report_id}`}
            className="inline-block text-sm text-accent hover:underline"
          >
            View research report
          </Link>
        ) : null}
      </div>

      <section className="space-y-3">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Confidence vs validation
        </h2>
        <ScoreSplit
          confidence={hypothesis.confidence}
          validationScore={evaluation?.validation_score}
          classification={
            evaluation?.status ?? artifact.pipeline_outcome ?? null
          }
        />
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Pipeline
        </h2>
        <HypothesisPipeline
          stages={artifact.pipeline_stages}
          outcome={artifact.pipeline_outcome}
          reason={artifact.pipeline_reason}
        />
      </section>

      {hypothesis.research_question ? (
        <section className="space-y-2">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Research question
          </h2>
          <p className="text-sm leading-relaxed text-ink-200">
            {hypothesis.research_question}
          </p>
        </section>
      ) : null}

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Statement
        </h2>
        <p className="text-sm leading-relaxed text-ink-200">
          {hypothesis.hypothesis_statement}
        </p>
      </section>

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Rationale
        </h2>
        <p className="text-sm leading-relaxed text-ink-300">
          {hypothesis.rationale}
        </p>
      </section>

      {opportunity ? (
        <section className="space-y-2">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Source opportunity
          </h2>
          <OpportunityCard opportunity={opportunity} />
        </section>
      ) : null}

      {anomalies.length > 0 ? (
        <section className="space-y-2">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Source anomalies
          </h2>
          <AnomalyTable anomalies={anomalies} />
        </section>
      ) : null}

      {plan ? (
        <section className="space-y-2">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Research plan
          </h2>
          <PlanReadable plan={plan} />
        </section>
      ) : null}

      {backtest ? (
        <section className="space-y-4">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Backtest
          </h2>
          {backtest.metrics?.event_count ? (
            <ResultEvidence metrics={backtest.metrics} side={plan?.entry_rules?.side} />
          ) : null}
          <BacktestDashboard
            equityCurve={backtest.equity_curve}
            trades={backtest.trades}
            metrics={backtest.metrics}
            bars={bars}
            symbol={chartSymbol}
          />
          {backtest.metrics ? <TradingCosts metrics={backtest.metrics} /> : null}
          {backtest.metrics ? <SectorComparison metrics={backtest.metrics} /> : null}
        </section>
      ) : null}

      {evaluation ? (
        <section className="space-y-3">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Critic evaluation
          </h2>
          {evaluation.strengths.length > 0 ? (
            <div className="space-y-1">
              <h3 className="text-xs uppercase tracking-wider text-ink-500">
                Strengths
              </h3>
              <ul className="space-y-1 text-sm text-ink-300">
                {evaluation.strengths.map((s) => (
                  <li key={s} className="before:mr-2 before:text-accent before:content-['›']">
                    {s}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {evaluation.weaknesses.length > 0 ? (
            <div className="space-y-1">
              <h3 className="text-xs uppercase tracking-wider text-ink-500">
                Weaknesses
              </h3>
              <ul className="space-y-1 text-sm text-ink-300">
                {evaluation.weaknesses.map((s) => (
                  <li key={s} className="before:mr-2 before:text-accent before:content-['›']">
                    {s}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}

      <section className="space-y-2">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Asset universe
        </h2>
        <p className="font-mono text-sm text-ink-200">
          {hypothesis.asset_universe.join(", ")}
        </p>
      </section>

      <section className="space-y-3">
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Signal conditions
        </h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[400px] border-collapse text-left text-sm">
            <thead>
              <tr className="border-b border-ink-700 text-xs uppercase tracking-wider text-ink-400">
                <th className="py-2 pr-3 font-medium">Feature</th>
                <th className="py-2 pr-3 font-medium">Op</th>
                <th className="py-2 font-medium">Value</th>
              </tr>
            </thead>
            <tbody>
              {hypothesis.signal_conditions.map((c, i) => (
                <tr
                  key={`${c.feature}-${i}`}
                  className="border-b border-ink-800 font-mono text-xs"
                >
                  <td className="py-2 pr-3 text-ink-200">{c.feature}</td>
                  <td className="py-2 pr-3 text-accent">{c.operator}</td>
                  <td className="py-2 text-ink-300">
                    {c.value}
                    {c.value_high != null ? ` … ${c.value_high}` : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      <ReviewActions hypothesisId={hypothesis.hypothesis_id} />
    </div>
  );
}
