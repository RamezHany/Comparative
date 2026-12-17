/**
 * Typed HTTP client for the FastAPI backend.
 *
 * Calls are same-origin by default and reach FastAPI through the Next.js
 * `/api` rewrite. An optional NEXT_PUBLIC_API_BASE overrides the target.
 * Failures are normalized into ApiError so the UI degrades gracefully.
 *
 * Authentication uses the HttpOnly session cookie only. Tokens are never
 * stored in the browser, never added to URLs, and mutating requests carry a
 * double-submit CSRF token read from the non-HttpOnly CSRF cookie.
 */

import { TERMINAL_EVENTS } from "./constants";
import type {
  ActiveRunResponse,
  AuthStatus,
  BenchmarkCancelResponse,
  BenchmarkEvent,
  BenchmarkEventName,
  BenchmarkRunDetail,
  BenchmarkRunSummary,
  BenchmarkSuiteListResponse,
  FinderInstallJob,
  FinderInstallRequest,
  FinderSearchResponse,
  HealthResponse,
  HardwareSnapshot,
  InstalledFitResponse,
  LeaderboardResponse,
  LifecycleStatus,
  LoginRequest,
  LoginResponse,
  ModelActionRequest,
  ModelActionResponse,
  ModelsResponse,
  RunCreateRequest,
} from "./types";

const configuredBase = (process.env.NEXT_PUBLIC_API_BASE || "").replace(/\/$/, "");

// Keep the displayed base stable while making the default request path same-origin.
export const API_BASE = configuredBase || "/api";

if (
  configuredBase.startsWith("http://") &&
  !/^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])/i.test(configuredBase)
) {
  console.warn(
    "NEXT_PUBLIC_API_BASE uses plaintext HTTP to a non-loopback host. " +
      "Use HTTPS so the session cookie is not exposed.",
  );
}

const BENCHMARK_EVENT_NAMES: readonly BenchmarkEventName[] = [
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

const CSRF_COOKIE_NAME = "bench_csrf";
const AUTH_EXPIRED_EVENT = "bench:auth-expired";
const AUTH_PATH_PREFIX = "/api/auth/";

function stripNulls(raw: unknown): unknown {
  if (raw === null) return undefined;
  if (Array.isArray(raw)) return raw.map(stripNulls);
  if (typeof raw === "object") {
    const cleaned: Record<string, unknown> = {};
    for (const [key, entry] of Object.entries(raw)) {
      if (entry !== null) {
        cleaned[key] = stripNulls(entry);
      }
    }
    return cleaned;
  }
  return raw;
}

function readCookie(name: string): string | undefined {
  if (typeof document === "undefined") return undefined;
  for (const part of document.cookie.split(";")) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return undefined;
}

/** Listen for a 401 from a protected endpoint so the UI can show the login gate. */
export function onAuthExpired(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(AUTH_EXPIRED_EVENT, listener);
  return () => window.removeEventListener(AUTH_EXPIRED_EVENT, listener);
}

function signalAuthExpired(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
  }
}

export class ApiError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function requestJson<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  const method = (init?.method || "GET").toUpperCase();
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = readCookie(CSRF_COOKIE_NAME);
    if (csrf) headers.set("X-CSRF-Token", csrf);
  }

  let response: Response;
  try {
    response = await fetch(`${configuredBase}${path}`, {
      cache: "no-store",
      ...init,
      credentials: "include",
      headers,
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
    if (response.status === 401 && !path.startsWith(AUTH_PATH_PREFIX)) {
      signalAuthExpired();
    }
    throw new ApiError(
      typeof detail === "string" && detail
        ? detail
        : `Backend responded with status ${response.status}.`,
      response.status,
    );
  }
  try {
    return stripNulls(await response.json()) as T;
  } catch {
    throw new ApiError("The backend returned a malformed response.", response.status);
  }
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

export function getActiveRun(): Promise<ActiveRunResponse> {
  return requestJson<ActiveRunResponse>("/api/benchmarks/runs/active");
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
  return `${configuredBase}/api/benchmarks/runs/${encodeURIComponent(runId)}/export.csv`;
}

export function getLeaderboardCsvUrl(): string {
  return `${configuredBase}/api/benchmarks/leaderboard/export.csv`;
}

export function getRunAiReviewUrl(runId: string): string {
  return `${configuredBase}/api/benchmarks/runs/${encodeURIComponent(runId)}/export-ai-review`;
}

export async function getRunAiReviewText(runId: string): Promise<string> {
  const response = await fetch(getRunAiReviewUrl(runId), {
    credentials: "include",
    cache: "no-store",
  });
  if (!response.ok) {
    throw new Error(`Unable to export AI review (${response.status})`);
  }
  return response.text();
}

export function getAuthMe(): Promise<AuthStatus> {
  return requestJson<AuthStatus>("/api/auth/me");
}

export function login(credentials: LoginRequest): Promise<LoginResponse> {
  return postJson<LoginResponse>("/api/auth/login", credentials);
}

export function logout(): Promise<AuthStatus> {
  return postJson<AuthStatus>("/api/auth/logout");
}

export function getInstalledFit(): Promise<InstalledFitResponse> {
  return requestJson<InstalledFitResponse>("/api/finder/installed-fit");
}

export function searchModels(
  query: string,
  useCase = "all",
  limit = 15,
): Promise<FinderSearchResponse> {
  const params = new URLSearchParams({
    q: query,
    use_case: useCase,
    limit: String(limit),
  });
  return requestJson<FinderSearchResponse>(`/api/finder/search?${params.toString()}`);
}

export function startModelInstall(
  request: FinderInstallRequest,
): Promise<FinderInstallJob> {
  return postJson<FinderInstallJob>("/api/finder/install", request);
}

export function getInstallJob(jobId: string): Promise<FinderInstallJob> {
  return requestJson<FinderInstallJob>(
    `/api/finder/install/${encodeURIComponent(jobId)}`,
  );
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
    `${configuredBase}/api/benchmarks/runs/${encodeURIComponent(runId)}/stream`,
    { withCredentials: Boolean(configuredBase) },
  );
  let closed = false;

  for (const name of BENCHMARK_EVENT_NAMES) {
    source.addEventListener(name, (message) => {
      if (!(message instanceof MessageEvent) || typeof message.data !== "string") {
        return;
      }
      try {
        const parsed = stripNulls(JSON.parse(message.data));
        if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
          return;
        }
        const raw = parsed as Record<string, unknown>;
        const nestedData =
          raw.data && typeof raw.data === "object" && !Array.isArray(raw.data)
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
        if (TERMINAL_EVENTS.has(name)) {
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
