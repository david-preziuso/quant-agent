import Link from "next/link";
import { notFound } from "next/navigation";
import { AgentTimeline } from "@/components/AgentTimeline";
import { api, ApiError } from "@/lib/api";
import { shortId } from "@/lib/format";

export const dynamic = "force-dynamic";

interface PageProps {
  params: Promise<{ runId: string }>;
}

export default async function ActivityPage({ params }: PageProps) {
  const { runId } = await params;

  let data;
  try {
    data = await api.getResearchRunActivity(runId);
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) notFound();
    throw e;
  }

  return (
    <div className="space-y-8">
      <div className="space-y-3">
        <div className="text-xs text-ink-500">
          <Link href="/" className="hover:text-ink-300">
            Brief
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
          Timeline of monitoring, hypothesis, planning, backtest, critic, and
          reporting agents for this research cycle.
        </p>
      </div>

      <AgentTimeline activities={data.activities} />
    </div>
  );
}
