import type { WhatHappensNext } from "@/lib/types";

interface WhatHappensNextSectionProps {
  next: WhatHappensNext;
}

export function WhatHappensNextSection({ next }: WhatHappensNextSectionProps) {
  return (
    <section className="space-y-3 border-t border-ink-800 pt-6">
      <h2 className="text-sm font-medium uppercase tracking-wider text-ink-400">
        What Happens Next?
      </h2>
      <div className="flex flex-wrap gap-6 font-mono text-sm text-ink-200">
        <div>
          <span className="text-lg text-ink-100">{next.proposed_count}</span>{" "}
          <span className="text-xs text-ink-500">proposed</span>
        </div>
        <div>
          <span className="text-lg text-ink-100">{next.queued_count}</span>{" "}
          <span className="text-xs text-ink-500">queued</span>
        </div>
        <div>
          <span className="text-lg text-ink-100">{next.awaiting_results_count}</span>{" "}
          <span className="text-xs text-ink-500">awaiting results</span>
        </div>
      </div>
      <p className="max-w-3xl text-sm leading-relaxed text-ink-300">{next.summary}</p>
      <p className="text-xs text-ink-500">
        Proposed experiments are not automatically executed unless they are explicitly
        queued in a future release.
      </p>
    </section>
  );
}
