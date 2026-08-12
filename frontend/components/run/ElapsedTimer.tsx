"use client";

import { useEffect, useState } from "react";
import { formatElapsed, isRunActive } from "@/lib/runPipeline";
import type { ResearchRunState } from "@/lib/types";

interface ElapsedTimerProps {
  startedAt: string | null;
  completedAt: string | null;
  state: ResearchRunState;
}

export function ElapsedTimer({ startedAt, completedAt, state }: ElapsedTimerProps) {
  const [now, setNow] = useState(() => Date.now());
  const active = isRunActive(state);

  useEffect(() => {
    if (!active) return;
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [active]);

  const label = active ? "Elapsed" : "Duration";
  const value = formatElapsed(startedAt, completedAt, now);

  return (
    <span className="font-mono text-[11px] text-ink-400">
      <span className="text-ink-500">{label} </span>
      {value}
    </span>
  );
}
