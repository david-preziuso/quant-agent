import Link from "next/link";
import { notFound } from "next/navigation";
import { AgentActivityTimeline } from "@/components/run/AgentActivityTimeline";
import { api, ApiError } from "@/lib/api";
import { shortId } from "@/lib/format";
import type { ResearchRunState } from "@/lib/types";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ runId: string }>;
}

export default async function ActivityPage({ params }: PageProps) {
  const { runId } = await params;

  let data;
  let runState: ResearchRunState = "COMPLETED";
  try {
    data = await api.getResearchRunActivity(runId);
    const run = await api.getResearchRun(runId).catch(() => null);
    if (run) runState = run.state;
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }

  return (
    <div className="space-y-8">
      <div className="space-y-3">
        <div className="text-xs text-ink-500">
          <Link href="/" className="hover:text-ink-300">
            Overview
          </Link>
          <span className="mx-2">/</span>
          <Link href={`/runs/${runId}`} className="hover:text-ink-300">
            run {shortId(runId)}
          </Link>
          <span className="mx-2">/</span>
          <span className="text-ink-400">activity</span>
        </div>
        <h1 className="text-2xl font-semibold tracking-tight text-ink-100">
          Agent activity
        </h1>
        <p className="max-w-2xl text-sm text-ink-400">
          Curated timeline of research actions for this cycle — monitoring through
          reporting. Raw JSON summaries are omitted for clarity.
        </p>
      </div>

      <AgentActivityTimeline activities={data.activities} state={runState} />
    </div>
  );
}
