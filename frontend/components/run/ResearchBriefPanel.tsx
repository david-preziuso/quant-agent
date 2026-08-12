import { EmptyState } from "@/components/run/EmptyState";
import { isRunActive } from "@/lib/runPipeline";
import type { ResearchBrief, ResearchRunState } from "@/lib/types";

interface ResearchBriefPanelProps {
  brief: ResearchBrief | null;
  state: ResearchRunState;
}

export function ResearchBriefPanel({ brief, state }: ResearchBriefPanelProps) {
  const summary = brief?.executive_summary?.trim() || brief?.headline?.trim() || "";
  const takeaway = brief?.what_the_ai_found?.[0]?.trim();
  const active = isRunActive(state);

  return (
    <section className="space-y-3">
      <h2 className="ql-section-label">Research Brief</h2>
      {!summary ? (
        <EmptyState
          title={
            active
              ? "Research summary will appear as the run progresses."
              : "No research summary is available for this run."
          }
          description={
            active
              ? "The agent is still assembling market evidence and experiment results."
              : undefined
          }
        />
      ) : (
        <div className="space-y-4">
          <p className="max-w-3xl text-[15px] leading-relaxed text-ink-200">{summary}</p>
          {takeaway ? (
            <div className="border-l-2 border-accent/50 pl-3">
              <div className="text-[10px] uppercase tracking-[0.14em] text-ink-500">
                Key takeaway
              </div>
              <p className="mt-1 max-w-2xl text-sm leading-relaxed text-ink-300">
                {takeaway}
              </p>
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}
