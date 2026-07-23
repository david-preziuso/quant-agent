import Link from "next/link";
import { BriefSummary } from "@/components/BriefSummary";
import { OpportunityCard } from "@/components/OpportunityCard";
import { RunList } from "@/components/RunList";
import { TriggerResearchButton } from "@/components/TriggerResearchButton";
import { api } from "@/lib/api";
import { normalizeCounts } from "@/lib/counts";
import { badgeClass, formatDateTime, shortId, statusTone } from "@/lib/format";
import type { EvaluationStatus, ResearchBrief, ResearchRunDetail } from "@/lib/types";

export const dynamic = "force-dynamic";

async function loadHomeData(): Promise<{
  runs: ResearchRunDetail[];
  brief: ResearchBrief | null;
  error: string | null;
}> {
  try {
    const runs = await api.listResearchRuns(30);
    if (runs.length === 0) {
      return { runs, brief: null, error: null };
    }
    const latest = runs[0];
    try {
      const brief = await api.getResearchRunBrief(latest.research_run_id);
      return {
        runs,
        brief: { ...brief, counts: normalizeCounts(brief.counts) },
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
          research_outcomes: {},
          recommended_next_research: [],
          opportunities: [],
        },
        error: null,
      };
    }
  } catch (e) {
    return {
      runs: [],
      brief: null,
      error:
        e instanceof Error
          ? e.message
          : "Unable to reach the API. Is the backend running?",
    };
  }
}

function outcomeEntries(
  outcomes: Record<string, unknown[]> | undefined,
): { key: string; items: unknown[] }[] {
  if (!outcomes) return [];
  return Object.entries(outcomes)
    .filter(([, items]) => Array.isArray(items) && items.length > 0)
    .map(([key, items]) => ({ key, items }));
}

export default async function HomePage() {
  const { runs, brief, error } = await loadHomeData();
  const opportunities = brief?.opportunities ?? [];
  const findings = brief?.what_the_ai_found ?? [];
  const nextResearch = brief?.recommended_next_research ?? [];
  const outcomes = outcomeEntries(brief?.research_outcomes);

  return (
    <div className="space-y-12">
      <section className="space-y-6">
        <div className="flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between">
          <div className="space-y-2">
            <h1 className="text-3xl font-semibold tracking-tight text-ink-100 sm:text-4xl">
              AI Research Brief
            </h1>
            <p className="max-w-xl text-sm leading-relaxed text-ink-400">
              Latest cycle summary from the multi-agent research pipeline.
            </p>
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
              <Link
                href={`/activity/${brief.research_run_id}`}
                className="hover:text-ink-200"
              >
                Activity
              </Link>
            </div>

            {brief.executive_summary ? (
              <p className="max-w-3xl text-base leading-relaxed text-ink-200">
                {brief.executive_summary}
              </p>
            ) : null}

            <BriefSummary
              runId={brief.research_run_id}
              counts={brief.counts}
              headline={brief.headline}
            />

            {findings.length > 0 ? (
              <section className="space-y-3">
                <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                  What the AI Found Today
                </h2>
                <ul className="space-y-2">
                  {findings.map((item) => (
                    <li
                      key={item}
                      className="text-sm leading-relaxed text-ink-300 before:mr-2 before:text-accent before:content-['›']"
                    >
                      {item}
                    </li>
                  ))}
                </ul>
              </section>
            ) : null}

            {opportunities.length > 0 ? (
              <section className="space-y-3 border-t border-ink-800 pt-6">
                <div className="flex items-baseline justify-between gap-4">
                  <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                    Opportunities
                  </h2>
                  <Link
                    href={`/runs/${brief.research_run_id}?tab=opportunities`}
                    className="text-xs text-accent hover:underline"
                  >
                    View all
                  </Link>
                </div>
                <div>
                  {opportunities.slice(0, 3).map((o) => (
                    <OpportunityCard
                      key={o.opportunity_id}
                      opportunity={o}
                      compact
                    />
                  ))}
                </div>
              </section>
            ) : null}

            {outcomes.length > 0 ? (
              <section className="space-y-4 border-t border-ink-800 pt-6">
                <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                  Research Outcomes
                </h2>
                <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
                  {outcomes.map(({ key, items }) => (
                    <div key={key} className="space-y-2">
                      <div className="flex items-center gap-2">
                        <span
                          className={`inline-flex rounded border px-2 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(statusTone(key as EvaluationStatus))}`}
                        >
                          {key.replace(/_/g, " ")}
                        </span>
                        <span className="font-mono text-xs text-ink-500">
                          {items.length}
                        </span>
                      </div>
                      <ul className="space-y-1 text-xs text-ink-400">
                        {items.slice(0, 4).map((item, i) => (
                          <li key={i} className="truncate">
                            {typeof item === "string"
                              ? item
                              : typeof item === "object" &&
                                  item !== null &&
                                  "title" in item
                                ? String((item as { title: unknown }).title)
                                : JSON.stringify(item)}
                          </li>
                        ))}
                      </ul>
                    </div>
                  ))}
                </div>
              </section>
            ) : null}

            {nextResearch.length > 0 ? (
              <section className="space-y-3 border-t border-ink-800 pt-6">
                <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                  Recommended Next Research
                </h2>
                <ul className="space-y-2">
                  {nextResearch.map((item) => (
                    <li
                      key={item}
                      className="text-sm leading-relaxed text-ink-300 before:mr-2 before:text-accent before:content-['›']"
                    >
                      {item}
                    </li>
                  ))}
                </ul>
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
        <div className="flex items-baseline justify-between gap-4">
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
