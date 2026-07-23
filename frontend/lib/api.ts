import type {
  ActivityListResponse,
  CreateResearchRunResponse,
  HumanReviewAction,
  HumanReviewResponse,
  Hypothesis,
  MarketAnomaly,
  ResearchBrief,
  ResearchReport,
  ResearchRunDetail,
} from "./types";

const API_BASE =
  process.env.NEXT_PUBLIC_API_URL?.replace(/\/$/, "") || "http://localhost:8000";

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

export const api = {
  baseUrl: API_BASE,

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

  listHypotheses(runId: string): Promise<Hypothesis[]> {
    return request(`/api/v1/hypotheses?runId=${runId}`);
  },

  getHypothesis(id: string): Promise<Hypothesis> {
    return request(`/api/v1/hypotheses/${id}`);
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
};
