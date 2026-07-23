import Link from "next/link";
import { notFound } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { badgeClass, shortId, statusTone } from "@/lib/format";
import type { ResearchReport } from "@/lib/types";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ id: string }>;
}

const SECTIONS: { key: keyof ResearchReport; label: string }[] = [
  { key: "why_investigated", label: "Why investigated" },
  { key: "triggering_anomaly_summary", label: "Triggering anomaly" },
  { key: "experiment_design", label: "Experiment design" },
  { key: "backtest_summary", label: "Backtest summary" },
  { key: "benchmark_comparison", label: "Benchmark comparison" },
  { key: "critic_evaluation", label: "Critic evaluation" },
  { key: "risks_and_limitations", label: "Risks & limitations" },
  { key: "final_assessment", label: "Final assessment" },
];

export default async function ReportPage({ params }: PageProps) {
  const { id } = await params;

  let report;
  try {
    report = await api.getReport(id);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }

  return (
    <article className="mx-auto max-w-3xl space-y-8">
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
            {report.status}
          </span>
        </div>
        <div className="flex flex-wrap gap-3 text-sm">
          <Link
            href={`/hypotheses/${report.hypothesis_id}`}
            className="text-accent hover:underline"
          >
            View hypothesis
          </Link>
          <Link
            href={`/activity/${report.research_run_id}`}
            className="text-ink-400 hover:text-ink-200"
          >
            Agent activity
          </Link>
        </div>
      </header>

      <div className="space-y-8">
        {SECTIONS.map(({ key, label }) => {
          const body = report[key];
          if (typeof body !== "string" || !body.trim()) return null;
          return (
            <section key={key} className="space-y-2">
              <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
                {label}
              </h2>
              <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink-200">
                {body}
              </p>
            </section>
          );
        })}
      </div>
    </article>
  );
}
