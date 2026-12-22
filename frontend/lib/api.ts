import type {
  ActivityListResponse,
  CreateResearchRunResponse,
  ExperimentHistoryResponse,
  Overview,
  PaperScorecard,
  HumanReviewAction,
  HumanReviewResponse,
  Hypothesis,
  HypothesisArtifact,
  HypothesisArtifactListResponse,
  MarketAnomaly,
  MarketBarSeries,
  OpportunityListResponse,
  ResearchBrief,
  ResearchExportResponse,
  ResearchOpportunity,
  ResearchQueueItem,
  ResearchReport,
  ResearchRunDetail,
  ResearchThread,
  SchedulerStatus,
} from "./types";

/** Browser-reachable API origin (baked in at build for client bundles). */
const PUBLIC_API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://localhost:8000";

/**
 * Server components/routes run inside the web container in Docker, where
 * `localhost` is not the API. Prefer `API_URL` (e.g. http://api:8000) there.
 */
const API_BASE =
  (typeof window === "undefined"
    ? process.env.API_URL?.replace(/\/$/, "")
    : undefined) || PUBLIC_API_BASE;

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    cache: "no-store",
  });

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, detail);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  return res.json() as Promise<T>;
}

function filenameFromContentDisposition(header: string | null): string | null {
  if (!header) return null;
  const match = /filename\*?=(?:UTF-8''|")?([^\";]+)"?/i.exec(header);
  if (!match?.[1]) return null;
  try {
    return decodeURIComponent(match[1].trim());
  } catch {
    return match[1].trim();
  }
}

export const api = {
  baseUrl: PUBLIC_API_BASE,

  getOverview(): Promise<Overview> {
    return request<Overview>("/api/v1/overview");
  },

  getPaperScorecard(): Promise<PaperScorecard> {
    return request<PaperScorecard>("/api/v1/paper-scorecard");
  },

  listExperiments(limit = 1000): Promise<ExperimentHistoryResponse> {
    return request<ExperimentHistoryResponse>(`/api/v1/experiments?limit=${limit}`);
  },

  listResearchRuns(limit = 50): Promise<ResearchRunDetail[]> {
    return request(`/api/v1/research-runs?limit=${limit}`);
  },

  getResearchRun(id: string): Promise<ResearchRunDetail> {
    return request(`/api/v1/research-runs/${id}`);
  },

  createResearchRun(body?: {
    trigger?: "MANUAL" | "SCHEDULED";
    universe?: string[];
    lookback_days?: number;
    max_hypotheses?: number;
  }): Promise<CreateResearchRunResponse> {
    return request("/api/v1/research-runs", {
      method: "POST",
      body: JSON.stringify({ trigger: "MANUAL", ...body }),
    });
  },

  getResearchRunActivity(runId: string): Promise<ActivityListResponse> {
    return request(`/api/v1/research-runs/${runId}/activity`);
  },

  getResearchRunBrief(runId: string): Promise<ResearchBrief> {
    return request(`/api/v1/research-runs/${runId}/brief`);
  },

  listAnomalies(runId: string): Promise<MarketAnomaly[]> {
    return request(`/api/v1/anomalies?runId=${runId}`);
  },

  getMarketBars(params: {
    symbol: string;
    start?: string;
    end?: string;
    limit?: number;
  }): Promise<MarketBarSeries> {
    const q = new URLSearchParams({ symbol: params.symbol });
    if (params.start) q.set("start", params.start);
    if (params.end) q.set("end", params.end);
    if (params.limit != null) q.set("limit", String(params.limit));
    return request(`/api/v1/market-bars?${q.toString()}`);
  },

  listOpportunities(runId: string): Promise<ResearchOpportunity[]> {
    return request<OpportunityListResponse>(
      `/api/v1/opportunities?runId=${runId}`,
    ).then((res) => res.opportunities);
  },

  listHypothesisArtifacts(runId: string): Promise<HypothesisArtifact[]> {
    return request<HypothesisArtifactListResponse>(
      `/api/v1/hypotheses?runId=${runId}`,
    ).then((res) => res.artifacts);
  },

  /** @deprecated Prefer listHypothesisArtifacts — list endpoint returns artifacts. */
  listHypotheses(runId: string): Promise<Hypothesis[]> {
    return this.listHypothesisArtifacts(runId).then((artifacts) =>
      artifacts.map((a) => a.hypothesis),
    );
  },

  getHypothesis(id: string): Promise<Hypothesis> {
    return request(`/api/v1/hypotheses/${id}`);
  },

  getHypothesisArtifact(id: string): Promise<HypothesisArtifact> {
    return request(`/api/v1/hypotheses/${id}/artifact`);
  },

  reviewHypothesis(
    id: string,
    action: HumanReviewAction,
    notes?: string,
  ): Promise<HumanReviewResponse> {
    return request(`/api/v1/hypotheses/${id}/review`, {
      method: "POST",
      body: JSON.stringify({ action, notes: notes || null }),
    });
  },

  getReport(id: string): Promise<ResearchReport> {
    return request(`/api/v1/reports/${id}`);
  },

  /** GET CSV export as a blob and trigger a browser download. */
  async downloadExport(runId: string): Promise<void> {
    await this._downloadExportFile(runId, "csv");
  },

  async downloadPdfExport(runId: string): Promise<void> {
    await this._downloadExportFile(runId, "pdf");
  },

  async _downloadExportFile(runId: string, format: "csv" | "pdf"): Promise<void> {
    const res = await fetch(
      `${PUBLIC_API_BASE}/api/v1/research-runs/${runId}/export/${format}`,
      { cache: "no-store" },
    );
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const body = (await res.json()) as { detail?: string };
        if (body.detail) detail = body.detail;
      } catch {
        /* ignore */
      }
      throw new ApiError(res.status, detail);
    }
    const blob = await res.blob();
    const filename =
      filenameFromContentDisposition(res.headers.get("Content-Disposition")) ||
      `research-run-${runId}.${format}`;
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  regenerateExport(runId: string): Promise<ResearchExportResponse> {
    return request(`/api/v1/research-runs/${runId}/export/csv`, {
      method: "POST",
    });
  },

  regeneratePdfExport(runId: string): Promise<ResearchExportResponse> {
    return request(`/api/v1/research-runs/${runId}/export/pdf`, {
      method: "POST",
    });
  },

  getSchedulerStatus(): Promise<SchedulerStatus> {
    return request("/api/v1/scheduler/status");
  },

  listResearchQueue(status?: string): Promise<ResearchQueueItem[]> {
    const q = status ? `?status=${encodeURIComponent(status)}` : "";
    return request(`/api/v1/research-queue${q}`);
  },

  cancelQueueItem(id: string): Promise<ResearchQueueItem> {
    return request(`/api/v1/research-queue/${id}/cancel`, { method: "POST" });
  },

  queueRecommendation(id: string): Promise<{ status: string }> {
    return request(`/api/v1/recommendations/${id}/queue`, { method: "POST" });
  },

  dismissRecommendation(id: string): Promise<{ status: string }> {
    return request(`/api/v1/recommendations/${id}/dismiss`, { method: "POST" });
  },

  listResearchThreads(limit = 50): Promise<ResearchThread[]> {
    return request(`/api/v1/research-threads?limit=${limit}`);
  },

  getResearchThread(id: string): Promise<ResearchThread> {
    return request(`/api/v1/research-threads/${id}`);
  },
};
