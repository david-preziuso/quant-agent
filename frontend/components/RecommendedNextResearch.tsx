import type { RecommendedResearch } from "@/lib/types";
import { badgeClass, priorityTone } from "@/lib/format";

interface RecommendedNextResearchProps {
  recommendations: RecommendedResearch[];
}

export function RecommendedNextResearch({
  recommendations,
}: RecommendedNextResearchProps) {
  if (recommendations.length === 0) return null;

  return (
    <section className="space-y-4 border-t border-ink-800 pt-6">
      <div>
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Recommended Next Research
        </h2>
        <p className="mt-1 max-w-2xl text-xs text-ink-500">
          Specific follow-up experiments derived from Critic evaluations. Status is{" "}
          <span className="font-mono text-ink-400">PROPOSED</span> — not automatically
          executed.
        </p>
      </div>
      <ul className="space-y-5">
        {recommendations.map((rec) => (
          <li key={rec.recommendation_id} className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-sm font-medium text-ink-100">{rec.title}</span>
              <span
                className={`inline-flex rounded border px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-wide ${badgeClass(priorityTone(rec.priority))}`}
              >
                {rec.priority}
              </span>
              <span className="font-mono text-[10px] uppercase tracking-wide text-ink-500">
                {rec.status}
              </span>
            </div>
            <p className="max-w-3xl text-sm leading-relaxed text-ink-200">
              {rec.research_question}
            </p>
            <p className="max-w-3xl text-xs leading-relaxed text-ink-400">
              <span className="text-ink-500">Rationale: </span>
              {rec.rationale}
            </p>
            <p className="max-w-3xl text-xs leading-relaxed text-ink-400">
              <span className="text-ink-500">Proposed change: </span>
              {rec.proposed_change}
            </p>
          </li>
        ))}
      </ul>
    </section>
  );
}
