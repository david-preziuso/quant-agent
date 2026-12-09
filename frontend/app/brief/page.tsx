import Link from "next/link";
import { LearningLoop } from "@/components/LearningLoop";
import { MarketObservations } from "@/components/MarketObservations";
import { OpportunityCard } from "@/components/OpportunityCard";
import { RecommendedNextResearch } from "@/components/RecommendedNextResearch";
import { ResearchThreadsPanel } from "@/components/ResearchThreadsPanel";
import { RunList } from "@/components/RunList";
import { RunSummary } from "@/components/RunSummary";
import { SchedulerStatusBadge } from "@/components/SchedulerStatusBadge";
import { TriggerResearchButton } from "@/components/TriggerResearchButton";
import { WhatHappensNextSection } from "@/components/WhatHappensNextSection";
import { WhatTheAiLearned } from "@/components/WhatTheAiLearned";
import { AutoRefresh } from "@/components/AutoRefresh";
import { api } from "@/lib/api";
import { normalizeCounts } from "@/lib/counts";
import { badgeClass, formatDateTime, shortId, statusTone } from "@/lib/format";
import type {
  EvaluationStatus,
  ResearchBrief,
  ResearchQueueItem,
  ResearchRunDetail,
  ResearchThread,
} from "@/lib/types";

export const dynamic = "force-dynamic";

const ACTIVE_STATES = new Set([
  "PENDING",
  "MONITORING",
  "OPPORTUNITIES_DETECTED",
  "HYPOTHESES_GENERATED",
  "RESEARCH_PLANNED",
  "BACKTESTING",
  "EVALUATING",
  "REPORTING",
]);

/** The run to brief: the one asked for, else the latest full research cycle.
 *  One-off experiment runs (re-tests, pre-registered batches) scan no market,
 *  so they would otherwise replace the brief with a near-empty one. */
function pickRun(runs: ResearchRunDetail[], runId?: string): ResearchRunDetail {
  if (runId) {
    const asked = runs.find((r) => r.research_run_id === runId);
    if (asked) return asked;
  }
  return (
    runs.find(
      (r) => ACTIVE_STATES.has(r.state) || normalizeCounts(r.counts).assets_analyzed > 0,
    ) ?? runs[0]
  );
}

async function loadHomeData(runId?: string): Promise<{
  runs: ResearchRunDetail[];
  brief: ResearchBrief | null;
  threads: ResearchThread[];
  queue: ResearchQueueItem[];
  error: string | null;
}> {
  try {
    const [runs, threads, queue] = await Promise.all([
      api.listResearchRuns(30),
      api.listResearchThreads(20).catch(() => [] as ResearchThread[]),
      api.listResearchQueue().catch(() => [] as ResearchQueueItem[]),
    ]);
    if (runs.length === 0) {
      return { runs, brief: null, threads, queue, error: null };
    }
    const latest = pickRun(runs, runId);
    try {
      const brief = await api.getResearchRunBrief(latest.research_run_id);
      return {
        runs,
        brief: { ...brief, counts: normalizeCounts(brief.counts) },
        threads,
        queue,
        error: null,
      };
    } catch {
      return {
        runs,
        brief: {
          research_run_id: latest.research_run_id,
          state: latest.state,
          headline: `Latest run ${shortId(latest.research_run_id)} — ${latest.state}`,
          counts: normalizeCounts(latest.counts),
          promising_hypothesis_ids: [],
          reports: [],
          executive_summary: "",
          what_the_ai_found: [],
          market_observations: [],
          what_the_ai_learned: [],
          research_outcomes: {},
          recommended_next_research: [],
          recommendations: [],
          brief_opportunities: [],
          learning_loops: [],
          opportunities: [],
        },
        threads,
        queue,
        error: null,
      };
    }
  } catch (e) {
    return {
      runs: [],
      brief: null,
      threads: [],
      queue: [],
      error:
        e instanceof Error
          ? e.message
          : "Unable to reach the API. Is the backend running?",
    };
  }
}

function outcomeLabel(key: string): string {
  switch (key) {
    case "promising":
      return "Promising";
    case "needs_more_research":
    case "needs_more":
      return "Needs More Research";
    case "rejected":
      return "Rejected";
    case "insufficient_evidence":
      return "Insufficient Evidence";
    case "invalid_hypotheses":
      return "Invalid Hypotheses";
    case "stopped_before_backtest":
      return "Stopped Before Backtest";
    default:
      return key.replace(/_/g, " ");
  }
}

function itemTitle(item: unknown): string {
  if (typeof item === "string") return item;
  if (typeof item === "object" && item !== null) {
    const obj = item as Record<string, unknown>;
    if (typeof obj.title === "string") return obj.title;
    if (typeof obj.reason === "string") return obj.reason;
    if (typeof obj.summary === "string") return obj.summary;
  }
  return JSON.stringify(item);
}

function outcomeEntries(
  outcomes: Record<string, unknown[]> | undefined,
): { key: string; items: unknown[] }[] {
  if (!outcomes) return [];
  const preferred = [
    "promising",
    "needs_more_research",
    "needs_more",
    "rejected",
    "insufficient_evidence",
    "invalid_hypotheses",
    "stopped_before_backtest",
  ];
  const entries = Object.entries(outcomes).filter(
    ([, items]) => Array.isArray(items) && items.length > 0,
  );
  entries.sort((a, b) => {
    const ia = preferred.indexOf(a[0]);
    const ib = preferred.indexOf(b[0]);
    if (ia === -1 && ib === -1) return a[0].localeCompare(b[0]);
    if (ia === -1) return 1;
    if (ib === -1) return -1;
    return ia - ib;
  });
  return entries.map(([key, items]) => ({ key, items }));
}

export default async function BriefPage({
  searchParams,
}: {
  searchParams: Promise<{ run?: string }>;
}) {
  const { run: runId } = await searchParams;
  const { runs, brief, threads, queue, error } = await loadHomeData(runId);
  const observations = brief?.market_observations?.length
    ? brief.market_observations
    : (brief?.what_the_ai_found ?? []).map((statement, i) => ({
        opportunity_id: `legacy-${i}`,
        symbol: "",
        statement,
        research_opportunity_score: 0,
        supporting_metrics: {},
        signal_highlights: [],
      }));
  const learnings = brief?.what_the_ai_learned ?? [];
  const recommendations = brief?.recommendations ?? [];
  const briefOpps = brief?.brief_opportunities?.length
    ? brief.brief_opportunities
    : (brief?.opportunities ?? []).map((opportunity) => ({
        opportunity,
        research_status: "NOT_INVESTIGATED" as const,
        hypotheses_generated: 0,
        why_interesting: opportunity.summary,
      }));
  const outcomes = outcomeEntries(brief?.research_outcomes);
  const learningLoops = brief?.learning_loops ?? [];
  const whatNext = brief?.what_happens_next;
  const autonomous = brief?.autonomous_research;

  return (
    <div className="space-y-12">
      <section className="space-y-6">
        <div className="flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between">
          <div className="space-y-2">
            <h1 className="text-3xl font-semibold tracking-tight text-ink-100 sm:text-4xl">
              Run brief
            </h1>
            <p className="max-w-xl text-sm leading-relaxed text-ink-400">
              What one research run observed, tested, learned, and proposes to
              investigate next. Pick another run under Recent runs.
            </p>
            <SchedulerStatusBadge />
          </div>
          <TriggerResearchButton />
        </div>

        {error ? (
          <div className="border border-red-900/60 bg-red-950/30 px-4 py-3 text-sm text-red-200">
            {error}
            <div className="mt-1 font-mono text-xs text-red-400/80">
              API: {api.baseUrl}
            </div>
          </div>
        ) : null}

        {brief ? (
          <div className="space-y-8">
            <div className="flex flex-wrap items-center gap-3 text-xs text-ink-400">
              <Link
                href={`/runs/${brief.research_run_id}`}
                className="font-mono text-accent hover:underline"
              >
                run {shortId(brief.research_run_id)}
              </Link>
              <span className="font-mono">{brief.state}</span>
              <AutoRefresh active={ACTIVE_STATES.has(brief.state)} />
              <Link
                href={`/activity/${brief.research_run_id}`}
                className="hover:text-ink-200"
              >
                Activity
              </Link>
            </div>

            {/* 1. Executive research summary */}
            {brief.executive_summary || brief.headline ? (
              <section className="space-y-2">
                <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                  Executive Research Summary
                </h2>
                <p className="max-w-3xl text-base leading-relaxed text-ink-100">
                  {brief.executive_summary || brief.headline}
                </p>
              </section>
            ) : null}

            {autonomous ? (
              <section className="space-y-3 border-t border-ink-800 pt-6">
                <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                  New Market Research vs Follow-Up Research
                </h2>
                <p className="max-w-3xl text-sm leading-relaxed text-ink-300">
                  {autonomous.summary}
                </p>
                <div className="grid gap-4 sm:grid-cols-2">
                  <div className="space-y-1 text-xs text-ink-400">
                    <div className="font-mono text-[10px] uppercase tracking-wider text-ink-500">
                      New market research
                    </div>
                    <div>{autonomous.new_assets_scanned} assets scanned</div>
                    <div>{autonomous.new_opportunities} opportunities</div>
                    <div>{autonomous.new_hypotheses} new hypotheses</div>
                    <div>{autonomous.new_experiments_completed} experiments completed</div>
                  </div>
                  <div className="space-y-1 text-xs text-ink-400">
                    <div className="font-mono text-[10px] uppercase tracking-wider text-ink-500">
                      Follow-up research
                    </div>
                    <div>{autonomous.followups_considered} considered</div>
                    <div>{autonomous.followups_completed} completed</div>
                    <div>{autonomous.followups_deferred} deferred</div>
                    <div>{autonomous.followups_failed} failed</div>
                  </div>
                </div>
              </section>
            ) : null}

            {/* 2. What the AI Learned */}
            <WhatTheAiLearned
              learnings={learnings}
              duplicateNote={brief.duplicate_research_note}
              executiveSummary={
                learnings.length === 0 ? brief.executive_summary : undefined
              }
            />

            {/* 3. Recommended Next Research */}
            <RecommendedNextResearch recommendations={recommendations} />

            {/* 4. Top Research Opportunities */}
            {briefOpps.length > 0 ? (
              <section className="space-y-3 border-t border-ink-800 pt-6">
                <div className="flex items-baseline justify-between gap-4">
                  <div>
                    <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                      Top Research Opportunities
                    </h2>
                    <p className="mt-1 max-w-2xl text-xs text-ink-500">
                      Research Opportunity Score measures unusual, information-rich
                      conditions — not expected return or strategy success probability.
                    </p>
                  </div>
                  <Link
                    href={`/runs/${brief.research_run_id}?tab=opportunities`}
                    className="text-xs text-accent hover:underline"
                  >
                    View all
                  </Link>
                </div>
                <div>
                  {briefOpps.slice(0, 3).map((b) => (
                    <OpportunityCard
                      key={b.opportunity.opportunity_id}
                      opportunity={b.opportunity}
                      brief={b}
                      compact
                    />
                  ))}
                </div>
              </section>
            ) : null}

            {/* Market observations */}
            {observations.length > 0 ? (
              <div className="border-t border-ink-800 pt-6">
                <MarketObservations
                  observations={observations}
                  runId={brief.research_run_id}
                />
              </div>
            ) : null}

            {/* Learning loop visualization */}
            <LearningLoop loops={learningLoops} />

            {/* What happens next */}
            {whatNext ? <WhatHappensNextSection next={whatNext} /> : null}

            <ResearchThreadsPanel threads={threads} queue={queue} />

            {/* 5. Run Summary (operational) */}
            <RunSummary runId={brief.research_run_id} counts={brief.counts} />

            {/* 6. Detailed pipeline outcomes (drill-down) */}
            {outcomes.length > 0 ? (
              <section className="space-y-4 border-t border-ink-800 pt-6">
                <div className="flex items-baseline justify-between gap-4">
                  <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                    Detailed Pipeline Outcomes
                  </h2>
                  <Link
                    href={`/runs/${brief.research_run_id}`}
                    className="text-xs text-accent hover:underline"
                  >
                    Open run
                  </Link>
                </div>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  {outcomes.map(({ key, items }) => (
                    <div key={key} className="space-y-2">
                      <div className="flex items-center gap-2">
                        <span
                          className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(statusTone(key as EvaluationStatus))}`}
                        >
                          {outcomeLabel(key)}
                        </span>
                        <span className="font-mono text-xs text-ink-500">
                          {items.length}
                        </span>
                      </div>
                      <ul className="space-y-1 text-xs text-ink-400">
                        {items.slice(0, 4).map((item, i) => (
                          <li key={i} className="truncate">
                            {itemTitle(item)}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}

            {brief.reports.length > 0 ? (
              <div className="space-y-2 border-t border-ink-800 pt-6">
                <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                  Reports from latest run
                </h2>
                <ul className="divide-y divide-ink-800">
                  {brief.reports.map((r) => (
                    <li key={r.report_id} className="py-3">
                      <Link
                        href={`/reports/${r.report_id}`}
                        className="text-sm text-ink-100 hover:text-accent"
                      >
                        {r.title}
                      </Link>
                      <div className="mt-1 font-mono text-[11px] text-ink-400">
                        {r.status}
                        {r.validation_score != null
                          ? ` · empirical ${r.validation_score}/100`
                          : ""}
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        ) : !error ? (
          <p className="text-sm text-ink-400">
            No research cycles yet. Start one with{" "}
            <span className="text-ink-200">Run Research Cycle</span>.
          </p>
        ) : null}
      </section>

      <section className="space-y-4">
        <div className="flex flex-wrap items-baseline justify-between gap-4">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Recent runs
          </h2>
          {runs[0]?.started_at ? (
            <span className="font-mono text-[11px] text-ink-500">
              latest {formatDateTime(runs[0].started_at)}
            </span>
          ) : null}
        </div>
        <RunList runs={runs} />
      </section>
    </div>
  );
}
