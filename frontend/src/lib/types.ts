/**
 * TypeScript mirror of the FastAPI response and request contracts.
 *
 * JSON null values returned by FastAPI are normalized to undefined at the
 * HTTP/SSE boundary in api.ts so optional fields use clean optional `?`
 * properties without `| null` unions leaking through the UI.
 */

export type ProviderType = "ollama" | "lmstudio" | "unsloth";
export type ExecutionProvider = "native" | "unsloth";

export type ModelType = "llm" | "embedding";

export interface DiscoveredModel {
  id: string;
  provider: ProviderType;
  model_key: string;
  display_name: string;
  model_type: ModelType;
  params?: string;
  quantization?: string;
  architecture?: string;
  size_bytes?: number;
  max_context_length?: number;
  trained_for_tool_use?: boolean;
  vision: boolean;
  is_loaded: boolean;
  capabilities: string[];
}

export interface HardwareSnapshot {
  timestamp: string;
  cpu_percent: number;
  cpu_freq_mhz?: number;
  cpu_cores: number;
  ram_total_mb: number;
  ram_used_mb: number;
  ram_available_mb: number;
  ram_percent: number;
  gpu_available: boolean;
  gpu_backend?: string;
  gpu_name?: string;
  vram_total_mb?: number;
  vram_used_mb?: number;
  vram_percent?: number;
  gpu_util_percent?: number;
  gpu_temp_c?: number;
}

export interface ProviderStatus {
  reachable: boolean;
  model_count: number;
  source: string;
  error?: string;
  limited?: boolean;
}

export interface LifecycleStatus {
  loaded_ollama: string[];
  loaded_lmstudio: string[];
  loaded_unsloth?: string[];
  unreachable_providers?: string[];
  clean: boolean;
}

export interface ModelActionRequest {
  provider: ProviderType;
  model_key: string;
}

export interface ModelActionResponse {
  provider?: ProviderType;
  model_key?: string;
  action: string;
  success: boolean;
  load_time_ms?: number;
  lifecycle: LifecycleStatus;
  error?: string;
}

export interface HealthResponse {
  status: string;
  service: string;
  timestamp: string;
}

export interface BenchmarkTaskInfo {
  id: string;
  title: string;
  category: string;
  uses_tools: boolean;
  tool_env: string;
}

export interface BenchmarkSuiteInfo {
  id: string;
  title: string;
  description: string;
  task_count: number;
  tasks: BenchmarkTaskInfo[];
}

export interface BenchmarkSuiteListResponse {
  suites: BenchmarkSuiteInfo[];
  total_tasks: number;
}

export type RunMode = "full" | "custom";

export interface RunCreateRequest {
  mode: RunMode;
  model_ids: string[];
  suite_ids: string[];
  task_ids?: string[];
  execution_provider?: ExecutionProvider;
  session_name?: string;
}

export interface RunSummary {
  models_total: number;
  models_completed: number;
  tasks_total: number;
  tasks_passed: number;
  score_sum: number;
  average_score: number;
  errors: string[];
  [key: string]: unknown;
}

export interface BenchmarkRunSummary {
  id: string;
  created_at: string;
  finished_at?: string;
  status: string;
  mode: string;
  execution_provider?: ExecutionProvider;
  session_name?: string;
  selected_models: string[];
  selected_suites: string[];
  selected_tasks?: string[];
  summary?: RunSummary;
  error?: string;
}

export interface CategoryWinner {
  key: string;
  model_id?: string;
  display_name?: string;
  provider?: ProviderType;
  value?: number;
}

export interface ModelProfile {
  model_id: string;
  display_name: string;
  provider: string;
  overall_score: number;
  pass_rate: number;
  avg_tokens_per_sec: number;
  avg_ttft_ms: number;
  peak_vram_mb: number;
  peak_ram_mb: number;
  category_scores: Record<string, number>;
  strengths: string[];
  weaknesses: string[];
  recommended_for: string[];
  avoid_for: string[];
  when_to_use: string;
}

export interface LeaderboardResponse {
  generated_at: string;
  model_count: number;
  task_count: number;
  winners: Record<string, CategoryWinner>;
  profiles: ModelProfile[];
}

export interface ToolCallTrace {
  turn: number;
  tool: string;
  arguments: Record<string, unknown>;
  result: unknown;
}

export interface TaskResultRow {
  run_id: string;
  model_id: string;
  provider: ProviderType;
  model_key: string;
  suite_id: string;
  task_id: string;
  task_title?: string;
  category?: string;
  status: string;
  score?: number;
  max_score?: number;
  passed: number;
  load_time_ms?: number;
  ttft_ms?: number;
  duration_ms?: number;
  prompt_tokens?: number;
  completion_tokens?: number;
  total_tokens?: number;
  tokens_per_sec?: number;
  peak_ram_mb?: number;
  peak_vram_mb?: number;
  avg_cpu_percent?: number;
  avg_gpu_util_percent?: number;
  system_prompt?: string;
  user_prompt?: string;
  raw_output?: string;
  tool_trace_json?: string | ToolCallTrace[];
  score_breakdown_json?: string | Record<string, unknown>;
  error?: string;
  created_at: string;
}

export interface BenchmarkRunDetail extends BenchmarkRunSummary {
  task_results: TaskResultRow[];
  report?: LeaderboardResponse;
}

export interface BenchmarkCancelResponse {
  run_id: string;
  cancelled: boolean;
  message: string;
}

export interface ModelsResponse {
  models: DiscoveredModel[];
  providers: Record<ProviderType, ProviderStatus>;
  lifecycle: LifecycleStatus;
}

export type BenchmarkEventName =
  | "model_loading"
  | "model_loaded"
  | "task_started"
  | "task_completed"
  | "model_unloading"
  | "model_unloaded"
  | "model_error"
  | "run_completed"
  | "run_failed"
  | "run_cancelled";

export interface BenchmarkEventData {
  model_id?: string;
  display_name?: string;
  provider?: ProviderType;
  load_time_ms?: number;
  suite_id?: string;
  task_id?: string;
  title?: string;
  score?: number;
  max_score?: number;
  passed?: boolean;
  status?: string;
  error?: string;
  clean?: boolean;
  summary?: RunSummary;
  [key: string]: unknown;
}

export interface BenchmarkEvent {
  event: BenchmarkEventName;
  run_id: string;
  timestamp: string;
  data: BenchmarkEventData;
}

/** Status returned by the auth endpoints and used by the login gate. */
export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
  username?: string;
}

export interface LoginRequest {
  username: string;
  password: string;
}

export interface LoginResponse extends AuthStatus {
  token?: string;
}

/** Snapshot of the run that was active when the page loaded. */
export interface ActiveRunResponse {
  active: boolean;
  run?: BenchmarkRunDetail;
  events: BenchmarkEvent[];
}

export type FitTier = "full_gpu" | "hybrid_gpu_ram" | "cpu_tight" | "wont_fit";

export interface HardwareBudget {
  vram_total_mb?: number;
  vram_free_mb?: number;
  ram_total_mb: number;
  ram_available_mb: number;
  recommended_max_model_gb: number;
}

export interface InstalledModelFit {
  model_id: string;
  provider: ProviderType;
  model_key: string;
  display_name: string;
  params?: string;
  quantization?: string;
  size_gb: number;
  estimated_vram_mb: number;
  estimated_total_mb: number;
  fit_tier: FitTier;
  fit_label: string;
  fit_score: number;
  trained_for_tool_use?: boolean;
  max_context_length?: number;
  estimate_source: string;
  reason: string;
}

export interface InstalledFitResponse {
  hardware: HardwareSnapshot;
  budget: HardwareBudget;
  recommendations: InstalledModelFit[];
}

export interface FinderSearchResult {
  repo_id: string;
  model_name: string;
  author?: string;
  downloads: number;
  likes: number;
  recommended_quant?: string;
  estimated_size_gb?: number;
  fit_tier: FitTier;
  fit_label: string;
  fit_score: number;
  tool_calling_likely: boolean;
  tags: string[];
  lms_install_command: string;
  reason: string;
}

export interface FinderSearchResponse {
  query: string;
  use_case: string;
  hardware: HardwareSnapshot;
  budget: HardwareBudget;
  results: FinderSearchResult[];
}

export interface FinderInstallRequest {
  provider: "lmstudio";
  target: string;
}

export interface FinderInstallJob {
  job_id: string;
  provider: string;
  target: string;
  status: "downloading" | "completed" | "failed";
  command: string;
  output_tail: string[];
  error?: string;
}
