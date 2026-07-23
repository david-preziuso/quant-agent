import Link from "next/link";
import { notFound } from "next/navigation";
import { AnomalyTable } from "@/components/AnomalyTable";
import { BriefSummary } from "@/components/BriefSummary";
import { DownloadCsvButton } from "@/components/DownloadCsvButton";
import { HypothesisOutcomeList } from "@/components/HypothesisOutcomeList";
import { OpportunityTable } from "@/components/OpportunityCard";
import { RunStatusPoller } from "@/components/RunStatusPoller";
import { api, ApiError } from "@/lib/api";
import { normalizeCounts } from "@/lib/counts";
import { badgeClass, formatDateTime, shortId, stateTone } from "@/lib/format";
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

  const [anomalies, opportunities, artifacts, brief] = await Promise.all([
    api.listAnomalies(id).catch(() => []),
    api.listOpportunities(id).catch(() => []),
    api.listHypothesisArtifacts(id).catch(() => []),
    api.getResearchRunBrief(id).catch(() => null),
  ]);

  const tabs = [
    { id: "overview", label: "Overview" },
    { id: "anomalies", label: `Anomalies (${anomalies.length})` },
    { id: "opportunities", label: `Opportunities (${opportunities.length})` },
    { id: "hypotheses", label: `Hypotheses (${artifacts.length})` },
    { id: "reports", label: `Reports (${brief?.reports.length ?? 0})` },
  ] as const;

  return (
    <div className="space-y-8">
      <div className="space-y-3">
        <div className="text-xs text-ink-500">
          <Link href="/" className="hover:text-ink-300">
            Brief
          </Link>
          <span className="mx-2">/</span>
          <span className="font-mono text-ink-400">runs/{shortId(id)}</span>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight text-ink-100">
            Research run
          </h1>
          <span
            className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(stateTone(run.state))}`}
          >
            {run.state}
          </span>
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-xs text-ink-400">
          <span>id {run.research_run_id}</span>
          <span>{run.trigger}</span>
          <span>started {formatDateTime(run.started_at)}</span>
          <span>completed {formatDateTime(run.completed_at)}</span>
        </div>
        {run.error ? (
          <p className="text-sm text-red-300">{run.error}</p>
        ) : null}
        <RunStatusPoller state={run.state} />
        <div className="flex flex-wrap items-center gap-4 text-sm">
          <Link
            href={`/activity/${id}`}
            className="text-accent hover:underline"
          >
            Agent activity
          </Link>
          {run.state === "COMPLETED" ? (
            <DownloadCsvButton runId={id} allowRegenerate />
          ) : null}
        </div>
      </div>

      <BriefSummary
        runId={id}
        counts={counts}
        headline={brief?.headline}
      />

      <nav className="flex flex-wrap gap-1 border-b border-ink-800">
        {tabs.map((t) => (
          <Link
            key={t.id}
            href={`/runs/${id}?tab=${t.id}`}
            className={`border-b-2 px-3 py-2 text-sm transition-colors ${
              activeTab === t.id
                ? "border-accent text-accent"
                : "border-transparent text-ink-400 hover:text-ink-200"
            }`}
          >
            {t.label}
          </Link>
        ))}
      </nav>

      {activeTab === "overview" ? (
        <section className="grid gap-8 lg:grid-cols-2">
          <div className="space-y-3">
            <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
              Top anomalies
            </h2>
            <AnomalyTable anomalies={anomalies.slice(0, 8)} />
            {anomalies.length > 8 ? (
              <Link
                href={`/runs/${id}?tab=anomalies`}
                className="text-sm text-accent hover:underline"
              >
                View all {anomalies.length}
              </Link>
            ) : null}
          </div>
          <div className="space-y-6">
            <div className="space-y-3">
              <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                Top opportunities
              </h2>
              {opportunities.length === 0 ? (
                <p className="text-sm text-ink-400">No opportunities yet.</p>
              ) : (
                <OpportunityTable
                  opportunities={opportunities.slice(0, 5)}
                  runId={id}
                />
              )}
            </div>
            <div className="space-y-3">
              <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                Hypotheses
              </h2>
              <HypothesisOutcomeList artifacts={artifacts.slice(0, 5)} />
              {artifacts.length > 5 ? (
                <Link
                  href={`/runs/${id}?tab=hypotheses`}
                  className="text-sm text-accent hover:underline"
                >
                  View all {artifacts.length}
                </Link>
              ) : null}
            </div>
          </div>
        </section>
      ) : null}

      {activeTab === "anomalies" ? (
        <section className="space-y-3">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Anomalies
          </h2>
          <AnomalyTable anomalies={anomalies} />
        </section>
      ) : null}

      {activeTab === "opportunities" ? (
        <section className="space-y-3">
          <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
            Opportunities
          </h2>
          <OpportunityTable opportunities={opportunities} runId={id} />
        </section>
      ) : null}

      {activeTab === "hypotheses" ? (
        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
              Hypotheses
            </h2>
            {outcome ? (
              <Link
                href={`/runs/${id}?tab=hypotheses`}
                className="font-mono text-xs text-accent hover:underline"
              >
                Clear filter: {outcome}
              </Link>
            ) : null}
          </div>
          <HypothesisOutcomeList
            artifacts={artifacts}
            outcomeFilter={outcome as HypothesisPipelineOutcome | undefined}
          />
        </section>
      ) : null}

      {activeTab === "reports" ? (
        <section className="space-y-3">
          {!brief || brief.reports.length === 0 ? (
            <p className="text-sm text-ink-400">No reports for this run yet.</p>
          ) : (
            <ul className="divide-y divide-ink-800">
              {brief.reports.map((r) => (
                <li key={r.report_id} className="py-4">
                  <Link
                    href={`/reports/${r.report_id}`}
                    className="text-base text-ink-100 hover:text-accent"
                  >
                    {r.title}
                  </Link>
                  <div className="mt-1 flex flex-wrap gap-3 font-mono text-xs text-ink-400">
                    <span>{r.status}</span>
                    <Link
                      href={`/hypotheses/${r.hypothesis_id}`}
                      className="hover:text-accent"
                    >
                      hypothesis {shortId(r.hypothesis_id)}
                    </Link>
                  </div>
                  <p className="mt-2 line-clamp-2 text-sm text-ink-400">
                    {r.final_assessment}
                  </p>
                </li>
              ))}
            </ul>
          )}
        </section>
      ) : null}
    </div>
  );
}
