/**
 * Typed HTTP client for the FastAPI backend.
 *
 * All calls target process.env.NEXT_PUBLIC_API_BASE, defaulting to the local
 * FastAPI service on port 8000. Failures are normalized into ApiError so the
 * UI can degrade gracefully when the backend is offline.
 *
 * Session cookies are always sent (credentials: "include"). When the auth
 * endpoint returns a bearer token it is kept in session storage and mirrored
 * into an Authorization header, so authentication works with either cookie or
 * token based sessions.
 */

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

const AUTH_TOKEN_KEY = "bench_auth_token";
const AUTH_EXPIRED_EVENT = "bench:auth-expired";
const AUTH_PATH_PREFIX = "/api/auth/";
let authToken: string | null = null;

function storedToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(AUTH_TOKEN_KEY);
  } catch {
    return null;
  }
}

/** Store or clear the bearer token returned by the login endpoint. */
export function setAuthToken(token: string | null): void {
  authToken = token;
  if (typeof window === "undefined") return;
  try {
    if (token) window.sessionStorage.setItem(AUTH_TOKEN_KEY, token);
    else window.sessionStorage.removeItem(AUTH_TOKEN_KEY);
  } catch {
    // Storage can be disabled; the in-memory token still applies to fetch calls.
  }
}

function currentToken(): string | null {
  if (authToken === null) authToken = storedToken();
  return authToken;
}

/** Listen for a 401 from a protected endpoint so the UI can show the login gate. */
export function onAuthExpired(listener: () => void): () => void {
  if (typeof window === "undefined") return () => {};
  window.addEventListener(AUTH_EXPIRED_EVENT, listener);
  return () => window.removeEventListener(AUTH_EXPIRED_EVENT, listener);
}

function signalAuthExpired(): void {
  setAuthToken(null);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(AUTH_EXPIRED_EVENT));
  }
}

/** Append the bearer token to URLs that cannot carry a header (CSV, EventSource). */
function withToken(url: string): string {
  const token = currentToken();
  if (!token) return url;
  try {
    const parsed = new URL(url);
    parsed.searchParams.set("token", token);
    return parsed.toString();
  } catch {
    const separator = url.includes("?") ? "&" : "?";
    return `${url}${separator}token=${encodeURIComponent(token)}`;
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
  const token = currentToken();
  if (token && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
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
    return (await response.json()) as T;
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
  return withToken(
    `${API_BASE}/api/benchmarks/runs/${encodeURIComponent(runId)}/export.csv`,
  );
}

export function getLeaderboardCsvUrl(): string {
  return withToken(`${API_BASE}/api/benchmarks/leaderboard/export.csv`);
}

export function getAuthMe(): Promise<AuthStatus> {
  return requestJson<AuthStatus>("/api/auth/me");
}

export async function login(credentials: LoginRequest): Promise<LoginResponse> {
  const response = await postJson<LoginResponse>("/api/auth/login", credentials);
  if (response.token) setAuthToken(response.token);
  return response;
}

export async function logout(): Promise<AuthStatus> {
  try {
    return await postJson<AuthStatus>("/api/auth/logout");
  } finally {
    setAuthToken(null);
  }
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
    withToken(
      `${API_BASE}/api/benchmarks/runs/${encodeURIComponent(runId)}/stream`,
    ),
    { withCredentials: true },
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
