"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import type { ResearchRunState } from "@/lib/types";

const TERMINAL: ResearchRunState[] = ["COMPLETED", "FAILED", "REJECTED"];

export function RunStatusPoller({ state }: { state: ResearchRunState }) {
  const router = useRouter();

  useEffect(() => {
    if (TERMINAL.includes(state)) return;
    const id = window.setInterval(() => {
      router.refresh();
    }, 2500);
    return () => window.clearInterval(id);
  }, [state, router]);

  if (TERMINAL.includes(state)) return null;

  return (
    <p className="sr-only" aria-live="polite">
      Research run in progress. Page refreshes automatically.
    </p>
  );
}
