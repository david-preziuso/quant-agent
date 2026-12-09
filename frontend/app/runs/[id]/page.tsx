import Link from "next/link";
import { notFound } from "next/navigation";
import { AnomalyTable } from "@/components/AnomalyTable";
import { HypothesisOutcomeList } from "@/components/HypothesisOutcomeList";
import { OpportunityTable } from "@/components/OpportunityCard";
import { RecommendedNextResearch } from "@/components/RecommendedNextResearch";
import { RunStatusPoller } from "@/components/RunStatusPoller";
import { WhatTheAiLearned } from "@/components/WhatTheAiLearned";
import { AgentActivityTimeline } from "@/components/run/AgentActivityTimeline";
import { EmptyState } from "@/components/run/EmptyState";
import { ExperimentList, FeaturedExperiment } from "@/components/run/FeaturedExperiment";
import { OutcomeSummary } from "@/components/run/OutcomeSummary";
import { ResearchBriefPanel } from "@/components/run/ResearchBriefPanel";
import {
  ResearchMemoryList,
  ResearchMemoryPanel,
  buildMemoryMatches,
} from "@/components/run/ResearchMemoryPanel";
import { ResearchPipeline } from "@/components/run/ResearchPipeline";
import { RunHeader } from "@/components/run/RunHeader";
import { RunTabs } from "@/components/run/RunTabs";
import { TopOpportunities } from "@/components/run/TopOpportunities";
import { api, ApiError } from "@/lib/api";
import { normalizeCounts } from "@/lib/counts";
import { shortId } from "@/lib/format";
import { isRunActive } from "@/lib/runPipeline";
import type { HypothesisPipelineOutcome } from "@/lib/types";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ id: string }>;
  searchParams: Promise<{ tab?: string; outcome?: string }>;
}

export default async function RunDetailPage({ params, searchParams }: PageProps) {
  const { id } = await params;
  const { tab, outcome } = await searchParams;
  const activeTab = tab ?? "overview";

  let run;
  try {
    run = await api.getResearchRun(id);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }

  const counts = normalizeCounts(run.counts);
  const active = isRunActive(run.state);

  const [anomalies, opportunities, artifacts, brief, activity] = await Promise.all([
    api.listAnomalies(id).catch(() => []),
    api.listOpportunities(id).catch(() => []),
    api.listHypothesisArtifacts(id).catch(() => []),
    api.getResearchRunBrief(id).catch(() => null),
    api.getResearchRunActivity(id).catch(() => ({ activities: [] })),
  ]);

  const recommendations = brief?.recommendations ?? [];
  const memoryMatches = buildMemoryMatches(artifacts, recommendations);
  const experimentCount = artifacts.filter(
    (a) =>
      a.backtest_result ||
      ["PROMISING", "NEEDS_MORE_RESEARCH", "REJECTED", "INSUFFICIENT_EVIDENCE", "ADVANCED_TO_BACKTESTING"].includes(
        a.pipeline_outcome || "",
      ),
  ).length;

  const tabs = [
    { id: "overview", label: "Overview" },
    { id: "opportunities", label: "Opportunities", count: opportunities.length },
    { id: "hypotheses", label: "Hypotheses", count: artifacts.length },
    { id: "experiments", label: "Experiments", count: experimentCount },
    { id: "memory", label: "Memory", count: memoryMatches.length },
    { id: "anomalies", label: "Anomalies", count: anomalies.length },
  ];

  const showDownstream = !active || counts.hypotheses_generated > 0 || counts.strategies_backtested > 0;

  return (
    <div className="space-y-8">
      <div className="text-xs text-ink-500">
        <Link href="/" className="hover:text-ink-300">
          Overview
        </Link>
        <span className="mx-2 text-ink-700">/</span>
        <span className="font-mono text-ink-400">run/{shortId(id)}</span>
      </div>

      <RunHeader run={run} />
      <RunStatusPoller state={run.state} />

      <ResearchPipeline runId={id} counts={counts} state={run.state} />
      <OutcomeSummary runId={id} counts={counts} />

      <RunTabs runId={id} tabs={tabs} activeTab={activeTab} outcome={outcome} />

      {activeTab === "overview" ? (
        <div className="space-y-10">
          <div className="grid gap-10 lg:grid-cols-12">
            <div className="space-y-10 lg:col-span-8">
              <ResearchBriefPanel brief={brief} state={run.state} />
              <TopOpportunities
                opportunities={opportunities}
                briefOpportunities={brief?.brief_opportunities}
                runId={id}
                state={run.state}
              />
              {showDownstream ? (
                <FeaturedExperiment
                  artifacts={artifacts}
                  reports={brief?.reports ?? []}
                  state={run.state}
                />
              ) : null}
              {brief &&
              ((brief.what_the_ai_learned?.length ?? 0) > 0 ||
                brief.executive_summary ||
                brief.duplicate_research_note) ? (
                <WhatTheAiLearned
                  learnings={brief.what_the_ai_learned ?? []}
                  duplicateNote={brief.duplicate_research_note}
                  executiveSummary={
                    !brief.what_the_ai_learned?.length
                      ? brief.executive_summary
                      : undefined
                  }
                />
              ) : active ? (
                <EmptyState
                  title="Learnings will appear after experiments are evaluated."
                  description="Empirical conclusions are generated only from completed results."
                />
              ) : null}
            </div>

            <aside className="space-y-8 lg:col-span-4">
              <div className="ql-surface space-y-8 px-4 py-4 sm:px-5">
                <AgentActivityTimeline
                  activities={activity.activities}
                  state={run.state}
                  compact
                />
                <div className="ql-divider" />
                <ResearchMemoryPanel
                  matches={memoryMatches}
                  counts={counts}
                  state={run.state}
                  recommendations={recommendations}
                />
              </div>
              {recommendations.length > 0 ? (
                <RecommendedNextResearch recommendations={recommendations} />
              ) : null}
              <div className="space-y-2 text-xs text-ink-500">
                <div className="ql-section-label">Run metadata</div>
                <p className="font-mono">{run.trigger}</p>
                <p>
                  Full agent log:{" "}
                  <Link href={`/activity/${id}`} className="text-accent hover:text-accent-dim">
                    open timeline
                  </Link>
                </p>
                {(brief?.reports.length ?? 0) > 0 ? (
                  <p>
                    Reports:{" "}
                    {brief!.reports.slice(0, 3).map((r, i) => (
                      <span key={r.report_id}>
                        {i > 0 ? ", " : ""}
                        <Link
                          href={`/reports/${r.report_id}`}
                          className="text-accent hover:text-accent-dim"
                        >
                          {r.title.slice(0, 28)}
                          {r.title.length > 28 ? "…" : ""}
                        </Link>
                      </span>
                    ))}
                  </p>
                ) : null}
              </div>
            </aside>
          </div>
        </div>
      ) : null}

      {activeTab === "anomalies" ? (
        <section className="space-y-3">
          <h2 className="ql-section-label">Anomalies</h2>
          {anomalies.length === 0 ? (
            <EmptyState
              title={
                active
                  ? "Waiting for anomaly detection to complete."
                  : "No qualifying anomalies were detected."
              }
            />
          ) : (
            <AnomalyTable anomalies={anomalies} />
          )}
        </section>
      ) : null}

      {activeTab === "opportunities" ? (
        <section className="space-y-3">
          <h2 className="ql-section-label">Opportunities</h2>
          {opportunities.length === 0 ? (
            <EmptyState
              title={
                active
                  ? "Waiting for opportunity ranking to complete."
                  : "No qualifying research opportunities were identified."
              }
            />
          ) : (
            <OpportunityTable opportunities={opportunities} runId={id} />
          )}
        </section>
      ) : null}

      {activeTab === "hypotheses" ? (
        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="ql-section-label">Hypotheses</h2>
            {outcome ? (
              <Link
                href={`/runs/${id}?tab=hypotheses`}
                className="font-mono text-xs text-accent hover:underline"
              >
                Clear filter: {outcome}
              </Link>
            ) : null}
          </div>
          {artifacts.length === 0 ? (
            <EmptyState
              title={
                active
                  ? "Hypothesis generation has not started yet."
                  : "No hypotheses for this run."
              }
            />
          ) : (
            <HypothesisOutcomeList
              artifacts={artifacts}
              outcomeFilter={outcome as HypothesisPipelineOutcome | undefined}
            />
          )}
        </section>
      ) : null}

      {activeTab === "experiments" ? (
        <section className="space-y-6">
          <FeaturedExperiment
            artifacts={artifacts}
            reports={brief?.reports ?? []}
            state={run.state}
          />
          <div>
            <h2 className="ql-section-label mb-3">All Experiments</h2>
            <ExperimentList artifacts={artifacts} state={run.state} />
          </div>
          {(brief?.reports.length ?? 0) > 0 ? (
            <div className="space-y-3 border-t border-ink-800 pt-6">
              <h2 className="ql-section-label">Reports</h2>
              <ul className="divide-y divide-ink-800">
                {brief!.reports.map((r) => (
                  <li key={r.report_id} className="py-3">
                    <Link
                      href={`/reports/${r.report_id}`}
                      className="text-ink-100 hover:text-accent"
                    >
                      {r.title}
                    </Link>
                    <p className="mt-1 line-clamp-2 text-sm text-ink-500">
                      {r.final_assessment}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
        </section>
      ) : null}

      {activeTab === "memory" ? (
        <section className="space-y-3">
          <h2 className="ql-section-label">Research Memory</h2>
          <ResearchMemoryList matches={memoryMatches} />
          {recommendations.length > 0 ? (
            <div className="border-t border-ink-800 pt-6">
              <RecommendedNextResearch recommendations={recommendations} />
            </div>
          ) : null}
        </section>
      ) : null}
    </div>
  );
}
