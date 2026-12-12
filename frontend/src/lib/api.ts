/**
 * Typed HTTP client for the FastAPI backend.
 *
 * All calls target process.env.NEXT_PUBLIC_API_BASE, defaulting to the local
 * FastAPI service on port 8000. Failures are normalized into ApiError so the
 * UI can degrade gracefully when the backend is offline.
 */

import type {
  BenchmarkCancelResponse,
  BenchmarkEvent,
  BenchmarkEventName,
  BenchmarkRunDetail,
  BenchmarkRunSummary,
  BenchmarkSuiteListResponse,
  HealthResponse,
  HardwareSnapshot,
  LeaderboardResponse,
  LifecycleStatus,
  ModelActionRequest,
  ModelActionResponse,
  ModelsResponse,
  RunCreateRequest,
} from "./types";

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8000";

export const BENCHMARK_EVENT_NAMES: BenchmarkEventName[] = [
  "model_loading",
  "model_loaded",
  "task_started",
  "task_completed",
  "model_unloading",
  "model_unloaded",
  "model_error",
  "run_completed",
  "run_failed",
  "run_cancelled",
];

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      cache: "no-store",
      ...init,
    });
  } catch {
    throw new ApiError("The backend service is unreachable.", 0);
  }
  if (!response.ok) {
    let detail = "";
    try {
      detail = (await response.json())?.detail ?? "";
    } catch {
      detail = await response.text().catch(() => "");
    }
    throw new ApiError(
      typeof detail === "string" && detail
        ? detail
        : `Backend responded with status ${response.status}.`,
      response.status,
    );
  }
  return (await response.json()) as T;
}

function postJson<T>(path: string, body?: unknown): Promise<T> {
  return requestJson<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
}

export function getHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/health");
}

export function getHardwareCurrent(): Promise<HardwareSnapshot> {
  return requestJson<HardwareSnapshot>("/api/hardware/current");
}

export function getLifecycleStatus(): Promise<LifecycleStatus> {
  return requestJson<LifecycleStatus>("/api/lifecycle/status");
}

export function getModels(
  refresh = false,
  includeEmbeddings = false,
): Promise<ModelsResponse> {
  const query = new URLSearchParams({
    refresh: String(refresh),
    include_embeddings: String(includeEmbeddings),
  });
  return requestJson<ModelsResponse>(`/api/models?${query.toString()}`);
}

export function loadModel(request: ModelActionRequest): Promise<ModelActionResponse> {
  return postJson<ModelActionResponse>("/api/models/load", request);
}

export function unloadModel(request: ModelActionRequest): Promise<ModelActionResponse> {
  return postJson<ModelActionResponse>("/api/models/unload", request);
}

export function unloadAllModels(): Promise<ModelActionResponse> {
  return postJson<ModelActionResponse>("/api/models/unload-all");
}

export function getSuites(): Promise<BenchmarkSuiteListResponse> {
  return requestJson<BenchmarkSuiteListResponse>("/api/benchmarks/suites");
}

export function startBenchmarkRun(
  request: RunCreateRequest,
): Promise<BenchmarkRunSummary> {
  return postJson<BenchmarkRunSummary>("/api/benchmarks/runs", request);
}

export function listRuns(limit = 100): Promise<BenchmarkRunSummary[]> {
  return requestJson<BenchmarkRunSummary[]>(
    `/api/benchmarks/runs?limit=${limit}`,
  );
}

export function getRunDetail(runId: string): Promise<BenchmarkRunDetail> {
  return requestJson<BenchmarkRunDetail>(
    `/api/benchmarks/runs/${encodeURIComponent(runId)}`,
  );
}

export function cancelRun(runId: string): Promise<BenchmarkCancelResponse> {
  return postJson<BenchmarkCancelResponse>(
    `/api/benchmarks/runs/${encodeURIComponent(runId)}/cancel`,
  );
}

export function getLeaderboard(): Promise<LeaderboardResponse> {
  return requestJson<LeaderboardResponse>("/api/benchmarks/leaderboard");
}

export function getRunCsvUrl(runId: string): string {
  return `${API_BASE}/api/benchmarks/runs/${encodeURIComponent(runId)}/export.csv`;
}

export function getLeaderboardCsvUrl(): string {
  return `${API_BASE}/api/benchmarks/leaderboard/export.csv`;
}

/**
 * Subscribe to the SSE progress stream for one run.
 * Returns a cleanup function that closes the connection.
 */
export function subscribeRunStream(
  runId: string,
  onEvent: (event: BenchmarkEvent) => void,
  onError?: () => void,
): () => void {
  const source = new EventSource(
    `${API_BASE}/api/benchmarks/runs/${encodeURIComponent(runId)}/stream`,
  );
  let closed = false;
  const terminalNames = new Set<BenchmarkEventName>([
    "run_completed",
    "run_failed",
    "run_cancelled",
  ]);

  for (const name of BENCHMARK_EVENT_NAMES) {
    source.addEventListener(name, (message) => {
      try {
        const raw = JSON.parse((message as MessageEvent).data) as Record<
          string,
          unknown
        >;
        const nestedData =
          raw.data && typeof raw.data === "object"
            ? (raw.data as BenchmarkEvent["data"])
            : (raw as BenchmarkEvent["data"]);
        const normalized: BenchmarkEvent = {
          event: name,
          run_id: typeof raw.run_id === "string" ? raw.run_id : runId,
          timestamp:
            typeof raw.timestamp === "string"
              ? raw.timestamp
              : new Date().toISOString(),
          data: nestedData,
        };
        if (terminalNames.has(name)) {
          closed = true;
          source.close();
        }
        onEvent(normalized);
      } catch {
        // Ignore malformed events; the next one still arrives.
      }
    });
  }
  if (onError) {
    source.onerror = () => {
      if (!closed) onError();
    };
  }
  return () => {
    closed = true;
    source.close();
  };
}
