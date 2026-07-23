import type { AgentActivityStatus, EvaluationStatus, ResearchRunState } from "./types";

export function shortId(id: string, len = 8): string {
  return id.slice(0, len);
}

export function formatDateTime(value: string | null | undefined): string {
  if (!value) return "—";
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return value;
  return d.toLocaleString(undefined, {
    year: "numeric",
    month: "short",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function formatPct(n: number): string {
  return `${(n * 100).toFixed(0)}%`;
}

export function stateTone(
  state: ResearchRunState,
): "neutral" | "active" | "ok" | "bad" {
  if (state === "COMPLETED") return "ok";
  if (state === "FAILED" || state === "REJECTED") return "bad";
  if (state === "PENDING") return "neutral";
  return "active";
}

export function statusTone(
  status: AgentActivityStatus | EvaluationStatus,
): "neutral" | "active" | "ok" | "bad" | "warn" {
  switch (status) {
    case "SUCCEEDED":
    case "PROMISING":
      return "ok";
    case "FAILED":
    case "REJECTED":
      return "bad";
    case "RETRYING":
    case "STARTED":
      return "active";
    case "NEEDS_MORE_RESEARCH":
      return "warn";
    default:
      return "neutral";
  }
}

export function badgeClass(tone: "neutral" | "active" | "ok" | "bad" | "warn"): string {
  switch (tone) {
    case "ok":
      return "bg-accent-muted/30 text-accent border-accent/40";
    case "bad":
      return "bg-red-950/50 text-red-300 border-red-800/60";
    case "active":
      return "bg-sky-950/40 text-sky-300 border-sky-800/50";
    case "warn":
      return "bg-amber-950/40 text-amber-300 border-amber-800/50";
    default:
      return "bg-ink-700/60 text-ink-300 border-ink-600";
  }
}
