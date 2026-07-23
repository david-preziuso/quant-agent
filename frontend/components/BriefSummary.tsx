import { ResearchFunnel } from "@/components/ResearchFunnel";
import type { ResearchRunCounts } from "@/lib/types";

interface BriefSummaryProps {
  runId: string;
  counts: ResearchRunCounts;
  headline?: string;
}

export function BriefSummary({ runId, counts, headline }: BriefSummaryProps) {
  return (
    <section className="space-y-4">
      {headline ? (
        <p className="max-w-3xl text-sm leading-relaxed text-ink-300">{headline}</p>
      ) : null}
      <ResearchFunnel runId={runId} counts={counts} compact />
    </section>
  );
}
