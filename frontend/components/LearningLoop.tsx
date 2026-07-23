import type { ResearchLearningLoop } from "@/lib/types";

interface LearningLoopProps {
  loops: ResearchLearningLoop[];
}

export function LearningLoop({ loops }: LearningLoopProps) {
  if (loops.length === 0) return null;

  return (
    <section className="space-y-6 border-t border-ink-800 pt-6">
      <div>
        <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
          Research Learning Loop
        </h2>
        <p className="mt-1 max-w-2xl text-xs text-ink-500">
          Observe → hypothesize → test → critique → learn → propose next experiment.
        </p>
      </div>
      {loops.map((loop) => (
        <article key={loop.opportunity_id} className="space-y-0">
          {loop.steps.map((step, i) => (
            <div key={`${loop.opportunity_id}-${i}`} className="relative pl-4">
              {i < loop.steps.length - 1 ? (
                <div className="absolute left-[7px] top-5 h-[calc(100%-8px)] w-px bg-ink-700" />
              ) : null}
              <div className="absolute left-0 top-1.5 h-3.5 w-3.5 rounded-full border border-ink-600 bg-ink-900" />
              <div className="pb-5">
                <div className="text-[10px] uppercase tracking-wider text-ink-500">
                  {step.kind}
                </div>
                <div className="text-sm font-medium text-ink-100">{step.title}</div>
                {step.detail ? (
                  <p className="mt-1 max-w-2xl text-xs leading-relaxed text-ink-400">
                    {step.detail}
                  </p>
                ) : null}
              </div>
            </div>
          ))}
        </article>
      ))}
    </section>
  );
}
