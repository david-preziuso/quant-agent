import Link from "next/link";
import { ForwardTracking } from "@/components/overview/ForwardTracking";
import { Markdown } from "@/components/overview/Markdown";
import { RunList } from "@/components/RunList";
import { TriggerResearchButton } from "@/components/TriggerResearchButton";
import { api } from "@/lib/api";
import { fmtPct } from "@/lib/backtestChart";
import {
  badgeClass,
  evaluationStatusLabel,
  formatDateTime,
  statusTone,
} from "@/lib/format";
import type { Overview, OverviewCandidate, ResearchRunDetail } from "@/lib/types";

export const dynamic = "force-dynamic";

function pct(x: number | null | undefined): string {
  return x == null ? "—" : `${x >= 0 ? "+" : ""}${fmtPct(x)}`;
}

function p3(x: number | null | undefined): string {
  return x == null ? "—" : x.toFixed(3);
}

function Stat({ label, value, note }: { label: string; value: string | number; note?: string }) {
  return (
    <div className="ql-surface-subtle px-4 py-3">
      <div className="font-mono text-2xl text-ink-100">{value}</div>
      <div className="mt-1 text-[11px] uppercase tracking-[0.12em] text-ink-500">{label}</div>
      {note ? <div className="mt-1 text-xs text-ink-500">{note}</div> : null}
    </div>
  );
}

function AutopilotStrip({ data }: { data: Overview["autopilot"] }) {
  const last = data.last_scheduled_run;
  const healthy = data.enabled && !data.circuit_breaker_open && data.failure_streak === 0;
  const tone = !data.enabled ? "neutral" : data.circuit_breaker_open ? "bad" : healthy ? "ok" : "warn";
  const label = !data.enabled
    ? "Autopilot off"
    : data.circuit_breaker_open
      ? "Autopilot paused"
      : healthy
        ? "Autopilot healthy"
        : "Autopilot degraded";
  return (
    <div className="ql-surface flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 text-sm">
      <span className={`inline-flex rounded border px-2 py-0.5 font-mono text-[11px] uppercase ${badgeClass(tone)}`}>
        {label}
      </span>
      <span className="text-ink-400">
        Next night{" "}
        <span className="font-mono text-ink-200">
          {data.next_run ? formatDateTime(data.next_run) : "not scheduled"}
        </span>
      </span>
      <span className="text-ink-400">
        Last night{" "}
        {last ? (
          <Link href={`/brief?run=${last.research_run_id}`} className="font-mono ql-link">
            {last.state.toLowerCase()} · {formatDateTime(last.started_at)}
          </Link>
        ) : (
          <span className="font-mono text-ink-500">none yet</span>
        )}
      </span>
      <span className="text-ink-400">
        Failures in a row{" "}
        <span className={`font-mono ${data.failure_streak ? "text-amber-300" : "text-ink-200"}`}>
          {data.failure_streak} / {data.max_consecutive_failures}
        </span>
      </span>
      <span className="text-ink-400">
        Re-tests per night <span className="font-mono text-ink-200">{data.retests_per_night}</span>
      </span>
      {data.circuit_breaker_open ? (
        <span className="basis-full text-xs text-red-300">
          {data.failure_streak} scheduled runs failed in a row, so new nightly runs are paused until
          one succeeds. Start one manually below.
        </span>
      ) : null}
    </div>
  );
}

function CandidateTable({ rows, rule }: { rows: OverviewCandidate[]; rule: string }) {
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="ql-section-label">Closest to a pre-registration</h2>
        <Link href="/history" className="text-xs ql-link">
          all experiments →
        </Link>
      </div>
      <p className="max-w-3xl text-xs leading-relaxed text-ink-500">{rule}</p>
      {rows.length === 0 ? (
        <p className="ql-surface-subtle px-4 py-6 text-sm text-ink-400">
          No open broad-universe results under the current methodology yet. The autopilot adds a
          few each night.
        </p>
      ) : (
        <div className="overflow-x-auto rounded border border-ink-800">
          <table className="w-full min-w-[980px] text-left text-sm">
            <thead className="bg-ink-900/80 font-mono text-[10px] uppercase tracking-[0.1em] text-ink-500">
              <tr>
                <th className="px-3 py-2">Idea</th>
                <th className="px-3 py-2">Stocks · events</th>
                <th className="px-3 py-2">Discovery</th>
                <th className="px-3 py-2">Validation</th>
                <th className="px-3 py-2">Without best year</th>
                <th className="px-3 py-2">p (BH-adj.)</th>
                <th className="px-3 py-2">Verdict</th>
                <th className="px-3 py-2">Bar</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.hypothesis_id} className="border-t border-ink-800 align-top hover:bg-ink-900/50">
                  <td className="max-w-[360px] px-3 py-2.5">
                    <Link href={`/hypotheses/${r.hypothesis_id}`} className="text-ink-100 hover:text-accent">
                      {r.title}
                    </Link>
                    <div className="mt-0.5 font-mono text-[11px] text-ink-500">
                      {r.side.toLowerCase()} · {r.holding_period}d hold
                    </div>
                  </td>
                  <td className="px-3 py-2.5 font-mono text-xs text-ink-300">
                    {r.universe_size} · {r.independent_event_count ?? "—"}
                  </td>
                  <td className={`px-3 py-2.5 font-mono text-xs ${(r.in_sample_mean_excess ?? 0) > 0 ? "text-ink-200" : "text-red-300"}`}>
                    {pct(r.in_sample_mean_excess)}
                  </td>
                  <td className={`px-3 py-2.5 font-mono text-xs ${(r.oos_mean_excess ?? 0) > 0 ? "text-ink-200" : "text-red-300"}`}>
                    {pct(r.oos_mean_excess)}
                  </td>
                  <td
                    className={`px-3 py-2.5 font-mono text-xs ${r.survives_without_best_year === false ? "text-red-300" : "text-ink-200"}`}
                  >
                    {pct(r.mean_without_best_year)}
                    {r.best_year ? <span className="text-ink-500"> (no {r.best_year})</span> : null}
                  </td>
                  <td className="px-3 py-2.5 font-mono text-xs text-ink-300">
                    {p3(r.pvalue)} <span className="text-ink-500">({p3(r.bh_adjusted_p)})</span>
                  </td>
                  <td className="px-3 py-2.5">
                    <span className={`inline-flex whitespace-nowrap rounded border px-1.5 py-0.5 text-[11px] ${badgeClass(statusTone(r.status))}`}>
                      {evaluationStatusLabel(r.status)}
                    </span>
                  </td>
                  <td className="whitespace-nowrap px-3 py-2.5 text-xs">
                    {r.meets_bar ? (
                      <span className="text-accent">meets bar</span>
                    ) : r.consistent === false ? (
                      <span className="text-ink-500">sign flips</span>
                    ) : r.survives_without_best_year === false ? (
                      <span className="text-ink-500">one-year edge</span>
                    ) : (
                      <span className="text-ink-500">p too high</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function Preregistrations({ items }: { items: Overview["preregistrations"] }) {
  return (
    <section className="space-y-3">
      <h2 className="ql-section-label">Pre-registrations</h2>
      {items.length === 0 ? (
        <p className="text-sm text-ink-400">None written yet.</p>
      ) : (
        <ul className="space-y-2">
          {items.map((p) => {
            const decided = Boolean(p.decision);
            const negative = decided && /not|stop|fail|reject/i.test(p.decision ?? "");
            return (
              <li key={p.name} className="ql-surface-subtle px-4 py-3">
                <div className="flex items-start justify-between gap-3">
                  <span className="text-sm text-ink-100 first-letter:uppercase">{p.title}</span>
                  <span
                    className={`shrink-0 rounded border px-1.5 py-0.5 text-[11px] ${badgeClass(
                      !decided ? "active" : negative ? "bad" : "ok",
                    )}`}
                  >
                    {decided ? p.decision : "in progress"}
                  </span>
                </div>
                <div className="mt-1 font-mono text-[11px] text-ink-500">
                  written {p.written} · {p.document}
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <p className="text-xs text-ink-500">
        A pre-registration fixes the test and the decision rule before any data is seen. Each
        final holdout is used at most once.
      </p>
    </section>
  );
}

export default async function OverviewPage() {
  let data: Overview | null = null;
  let runs: ResearchRunDetail[] = [];
  let error: string | null = null;
  try {
    [data, runs] = await Promise.all([api.getOverview(), api.listResearchRuns(8)]);
  } catch (e) {
    error = e instanceof Error ? e.message : "Unable to reach the API. Is the backend running?";
  }

  return (
    <div className="space-y-10">
      <section className="flex flex-col gap-6 sm:flex-row sm:items-end sm:justify-between">
        <div className="space-y-2">
          <h1 className="text-3xl font-semibold tracking-tight text-ink-100 sm:text-4xl">
            Research overview
          </h1>
          <p className="max-w-2xl text-sm leading-relaxed text-ink-400">
            Where the evidence stands across every run: how much has been tested, which broad
            results are closest to a pre-registered test, and what the pre-registrations decided.
          </p>
        </div>
        <TriggerResearchButton />
      </section>

      {error ? (
        <div className="rounded border border-red-900/60 bg-red-950/30 px-4 py-3 text-sm text-red-200">
          {error}
          <div className="mt-1 font-mono text-xs text-red-400/80">API: {api.baseUrl}</div>
        </div>
      ) : null}

      {data ? (
        <>
          <AutopilotStrip data={data.autopilot} />

          <section className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Stat label="Experiments" value={data.evidence.experiments} note={`${data.evidence.ideas} distinct ideas`} />
            <Stat
              label="Distinct trials"
              value={data.evidence.distinct_trials}
              note={`${data.evidence.distinct_rules} rules · ${data.evidence.with_pvalue} tests incl. re-runs`}
            />
            <Stat
              label={`On methodology v${data.current_methodology_version}`}
              value={data.evidence.current_methodology}
              note={`${data.evidence.stale} measured under older versions`}
            />
            <Stat
              label="Broad universe"
              value={data.evidence.broad_universe}
              note="tested on 10+ stocks"
            />
            <Stat
              label="Final holdouts used"
              value={data.evidence.holdouts_evaluated}
              note="each can be used once"
            />
          </section>

          <CandidateTable rows={data.candidates} rule={data.candidate_rule} />

          <ForwardTracking data={data.forward} />

          <div className="grid gap-10 lg:grid-cols-[3fr_2fr]">
            <section className="space-y-3">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h2 className="ql-section-label">Latest autopilot digest</h2>
                {data.autopilot.latest_digest ? (
                  <span className="font-mono text-[11px] text-ink-500">
                    {data.autopilot.latest_digest.name}
                  </span>
                ) : null}
              </div>
              <div className="ql-surface max-h-[560px] overflow-y-auto px-4 py-4">
                {data.autopilot.latest_digest ? (
                  <Markdown source={data.autopilot.latest_digest.markdown} />
                ) : (
                  <p className="text-sm text-ink-400">No nightly digest yet.</p>
                )}
              </div>
            </section>
            <Preregistrations items={data.preregistrations} />
          </div>

          <section className="space-y-3">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="ql-section-label">Recent runs</h2>
              {runs[0] ? (
                <Link href="/brief" className="text-xs ql-link">
                  latest run brief →
                </Link>
              ) : null}
            </div>
            <RunList runs={runs} />
          </section>

          <p className="font-mono text-[11px] text-ink-600">
            Research output only, not investment advice.
          </p>
        </>
      ) : null}
    </div>
  );
}
