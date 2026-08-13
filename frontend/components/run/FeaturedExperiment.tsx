import Link from "next/link";
import { EmptyState } from "@/components/run/EmptyState";
import {
  badgeClass,
  evaluationStatusLabel,
  pipelineOutcomeLabel,
  pipelineOutcomeTone,
  statusTone,
} from "@/lib/format";
import { isRunActive } from "@/lib/runPipeline";
import type {
  HypothesisArtifact,
  PerformanceMetrics,
  ResearchReport,
  ResearchRunState,
} from "@/lib/types";

interface MetricGroupProps {
  items: { label: string; value: string }[];
}

export function MetricGroup({ items }: MetricGroupProps) {
  return (
    <dl className="grid grid-cols-2 gap-3 sm:grid-cols-4">
      {items.map((item) => (
        <div key={item.label}>
          <dt className="text-[10px] uppercase tracking-[0.12em] text-ink-500">
            {item.label}
          </dt>
          <dd className="mt-0.5 font-mono text-sm tabular-nums text-ink-100">
            {item.value}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function fmtPct(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "—";
  return `${(n * 100).toFixed(2)}%`;
}

function fmtNum(n: number | null | undefined): string {
  if (n == null || !Number.isFinite(n)) return "—";
  return String(Math.round(n));
}

function pickFeatured(
  artifacts: HypothesisArtifact[],
  reports: ResearchReport[],
): {
  title: string;
  status: string;
  source: "Current Run" | "Research Memory";
  metrics: PerformanceMetrics | null;
  conclusion: string | null;
  hypothesisId: string | null;
  reportId: string | null;
  fromMemory: boolean;
  evaluation: HypothesisArtifact["evaluation"];
  lineageNote: string | null;
} | null {
  const withBacktest = artifacts.filter(
    (a) => a.backtest_result && a.backtest_result.equity_curve.length >= 0,
  );
  const followups = withBacktest.filter(
    (a) =>
      (a.hypothesis.research_type || "").toUpperCase() === "FOLLOW_UP" ||
      (a.hypothesis.research_generation || 0) > 0,
  );
  const fresh =
    followups[0] ||
    withBacktest.find((a) =>
      ["PROMISING", "NEEDS_MORE_RESEARCH", "REJECTED", "INSUFFICIENT_EVIDENCE"].includes(
        a.pipeline_outcome || "",
      ),
    ) ||
    withBacktest[0];

  const lineageFrom = (a: HypothesisArtifact): string | null => {
    const hyp = a.hypothesis as HypothesisArtifact["hypothesis"] & {
      lineage?: Record<string, unknown>;
      experiment_spec?: Record<string, unknown>;
      memory_metadata?: Record<string, unknown>;
    };
    const lin = (hyp.lineage || hyp.experiment_spec || {}) as Record<string, unknown>;
    const origin = typeof lin.origin_hypothesis_symbol === "string" ? lin.origin_hypothesis_symbol : null;
    const matched = typeof lin.matched_prior_symbol === "string" ? lin.matched_prior_symbol : null;
    const mode = typeof lin.experiment_mode === "string" ? lin.experiment_mode : null;
    const univ = Array.isArray(lin.experiment_universe) ? lin.experiment_universe : null;
    const bits: string[] = [];
    if (origin) bits.push(`Origin ${origin}`);
    if (matched && matched !== origin) bits.push(`Matched prior ${matched}`);
    if (mode === "EVENT_STUDY" || (univ && univ.length >= 5)) {
      bits.push(`Universe ${univ?.length ?? "cross-sectional"}`);
    }
    return bits.length ? bits.join(" · ") : null;
  };

  if (fresh?.backtest_result) {
    return {
      title: fresh.hypothesis.title,
      status:
        fresh.evaluation?.status ||
        fresh.pipeline_outcome ||
        "COMPLETED",
      source: "Current Run",
      metrics: fresh.backtest_result.metrics,
      conclusion:
        fresh.evaluation?.unresolved_question ||
        fresh.evaluation?.weaknesses?.[0] ||
        fresh.pipeline_reason ||
        null,
      hypothesisId: fresh.hypothesis.hypothesis_id,
      reportId: fresh.report_id || null,
      fromMemory: false,
      evaluation: fresh.evaluation,
      lineageNote: lineageFrom(fresh),
    };
  }

  const memory = artifacts.find((a) =>
    ["SKIPPED_DUPLICATE", "FOLLOW_UP_CREATED", "DUPLICATE_REJECTED"].includes(
      a.pipeline_outcome || "",
    ),
  );
  if (memory) {
    const meta = (memory.hypothesis.memory_metadata || {}) as Record<
      string,
      unknown
    >;
    const priorMetrics =
      meta.previous_metrics && typeof meta.previous_metrics === "object"
        ? (meta.previous_metrics as PerformanceMetrics)
        : null;
    return {
      title:
        (typeof meta.previous_title === "string" && meta.previous_title) ||
        memory.hypothesis.title,
      status:
        (typeof meta.previous_classification === "string" &&
          meta.previous_classification) ||
        memory.pipeline_outcome ||
        "MEMORY",
      source: "Research Memory",
      metrics: priorMetrics,
      conclusion: memory.pipeline_reason,
      hypothesisId: memory.hypothesis.hypothesis_id,
      reportId: null,
      fromMemory: true,
      evaluation: memory.evaluation,
      lineageNote: lineageFrom(memory),
    };
  }

  if (reports[0]) {
    const r = reports[0];
    return {
      title: r.title,
      status: r.status,
      source: "Current Run",
      metrics: r.metrics || null,
      conclusion: r.final_assessment,
      hypothesisId: r.hypothesis_id,
      reportId: r.report_id,
      fromMemory: false,
      evaluation: null,
      lineageNote: null,
    };
  }

  return null;
}

interface FeaturedExperimentProps {
  artifacts: HypothesisArtifact[];
  reports: ResearchReport[];
  state: ResearchRunState;
}

export function FeaturedExperiment({
  artifacts,
  reports,
  state,
}: FeaturedExperimentProps) {
  const featured = pickFeatured(artifacts, reports);
  const active = isRunActive(state);

  return (
    <section className="space-y-4">
      <h2 className="ql-section-label">Featured Experiment</h2>
      {!featured ? (
        <EmptyState
          title={
            active
              ? "Experiments will appear after backtesting begins."
              : "No featured experiment for this run."
          }
          description={
            active
              ? "Downstream results stay quiet until the pipeline reaches evaluation."
              : undefined
          }
        />
      ) : (
        <div className="ql-surface space-y-4 px-4 py-4 sm:px-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-2">
              {featured.hypothesisId ? (
                <Link
                  href={`/hypotheses/${featured.hypothesisId}`}
                  className="text-lg font-medium text-ink-100 hover:text-accent"
                >
                  {featured.title}
                </Link>
              ) : (
                <h3 className="text-lg font-medium text-ink-100">{featured.title}</h3>
              )}
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`inline-flex rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(
                    featured.fromMemory
                      ? "neutral"
                      : statusTone(featured.status),
                  )}`}
                >
                  {evaluationStatusLabel(featured.status) ||
                    pipelineOutcomeLabel(featured.status)}
                </span>
                <span className="text-[11px] text-ink-500">
                  Source: {featured.source}
                </span>
              </div>
            </div>
            {featured.reportId ? (
              <Link
                href={`/reports/${featured.reportId}`}
                className="text-xs text-accent hover:text-accent-dim"
              >
                Open report →
              </Link>
            ) : null}
          </div>

          {featured.lineageNote ? (
            <p className="text-[11px] text-ink-500">{featured.lineageNote}</p>
          ) : null}

          {featured.metrics ? (
            <MetricGroup
              items={[
                {
                  label: "Raw events",
                  value: fmtNum(
                    featured.metrics.event_count ?? featured.metrics.n_trades,
                  ),
                },
                {
                  label: "Independent",
                  value: fmtNum(featured.metrics.independent_event_count),
                },
                {
                  label: "Mean event excess",
                  value: fmtPct(
                    featured.metrics.event_mean_excess_return ??
                      featured.metrics.excess_return,
                  ),
                },
                {
                  label: "Portfolio excess",
                  value: fmtPct(featured.metrics.excess_return),
                },
              ]}
            />
          ) : (
            <p className="text-sm text-ink-500">
              {featured.fromMemory
                ? "Prior metrics available in Research Memory lineage — not re-run this cycle."
                : "Metrics unavailable."}
            </p>
          )}

          {featured.metrics?.statistical_inference_available === false ? (
            <p className="font-mono text-xs text-ink-400">
              Statistical inference unavailable — confidence intervals suppressed;
              descriptive metrics only.
            </p>
          ) : featured.metrics?.event_excess_ci_low != null &&
            featured.metrics?.event_excess_ci_high != null ? (
            <p className="font-mono text-xs text-ink-400">
              95% CI{" "}
              {fmtPct(featured.metrics.event_excess_ci_low)} →{" "}
              {fmtPct(featured.metrics.event_excess_ci_high)}
            </p>
          ) : null}

          {featured.metrics?.signal_vs_strategy_flag ? (
            <p className="text-xs text-ink-400">
              Signal vs strategy:{" "}
              <span className="font-mono text-ink-200">
                {featured.metrics.signal_vs_strategy_flag}
              </span>
            </p>
          ) : null}

          {featured.evaluation?.evidence_gates &&
          featured.evaluation.evidence_gates.length > 0 ? (
            <div className="border-t border-ink-800 pt-3">
              <div className="text-[10px] uppercase tracking-[0.14em] text-ink-500">
                Evidence gates
              </div>
              <ul className="mt-2 space-y-1.5">
                {featured.evaluation.evidence_gates.map((g) => (
                  <li
                    key={g.name}
                    className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5 font-mono text-[11px]"
                  >
                    <span className="text-ink-300">{g.name}</span>
                    <span
                      className={
                        g.state === "PASS"
                          ? "text-emerald-400"
                          : g.state === "FAIL"
                            ? "text-red-300"
                            : g.state === "PARTIAL"
                              ? "text-amber-300"
                              : "text-ink-500"
                      }
                    >
                      {g.state}
                    </span>
                    {g.detail ? (
                      <span className="text-ink-500">{g.detail}</span>
                    ) : null}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {featured.conclusion ? (
            <div className="border-t border-ink-800 pt-3">
              <div className="text-[10px] uppercase tracking-[0.14em] text-ink-500">
                {featured.evaluation?.unresolved_question
                  ? "Unresolved question"
                  : "Research conclusion"}
              </div>
              <p className="mt-1 max-w-3xl text-sm leading-relaxed text-ink-300">
                {featured.conclusion}
              </p>
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}

interface ExperimentListProps {
  artifacts: HypothesisArtifact[];
  state: ResearchRunState;
}

export function ExperimentList({ artifacts, state }: ExperimentListProps) {
  const experiments = artifacts.filter(
    (a) =>
      a.backtest_result ||
      ["PROMISING", "NEEDS_MORE_RESEARCH", "REJECTED", "INSUFFICIENT_EVIDENCE", "ADVANCED_TO_BACKTESTING", "BACKTEST_FAILED"].includes(
        a.pipeline_outcome || "",
      ),
  );
  const active = isRunActive(state);

  if (experiments.length === 0) {
    return (
      <EmptyState
        title={
          active
            ? "No experiments have reached backtesting yet."
            : "No experiments were executed in this run."
        }
      />
    );
  }

  return (
    <ul className="divide-y divide-ink-800">
      {experiments.map((a) => {
        const m = a.backtest_result?.metrics;
        return (
          <li key={a.hypothesis.hypothesis_id} className="py-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <Link
                href={`/hypotheses/${a.hypothesis.hypothesis_id}`}
                className="text-base text-ink-100 hover:text-accent"
              >
                {a.hypothesis.title}
              </Link>
              {a.pipeline_outcome ? (
                <span
                  className={`inline-flex rounded-full border px-2 py-0.5 font-mono text-[10px] uppercase ${badgeClass(pipelineOutcomeTone(a.pipeline_outcome))}`}
                >
                  {pipelineOutcomeLabel(a.pipeline_outcome)}
                </span>
              ) : null}
            </div>
            {m ? (
              <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-ink-500">
                <span>
                  Raw {fmtNum(m.event_count ?? m.n_trades)}
                  {m.independent_event_count != null
                    ? ` / Indep ${fmtNum(m.independent_event_count)}`
                    : ""}
                </span>
                <span>
                  Excess{" "}
                  {fmtPct(m.event_mean_excess_return ?? m.excess_return)}
                </span>
                <span>Sharpe {m.sharpe.toFixed(2)}</span>
              </div>
            ) : null}
            {a.evaluation?.evidence_gates && a.evaluation.evidence_gates.length > 0 ? (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {a.evaluation.evidence_gates.slice(0, 6).map((g) => (
                  <span
                    key={g.name}
                    className="rounded border border-ink-700 px-1.5 py-0.5 font-mono text-[10px] text-ink-400"
                    title={g.detail || g.name}
                  >
                    {g.name.replace(/_/g, " ")} {g.state}
                  </span>
                ))}
              </div>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}
