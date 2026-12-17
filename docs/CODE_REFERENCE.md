# Code Reference

This is the developer reference for AI Local Bench. Every module, class, function, endpoint, setting, and file path below is taken from the source tree in this repository. For the high-level design, see [ARCHITECTURE.md](ARCHITECTURE.md); for task definitions and scoring rules, see [BENCHMARKS.md](BENCHMARKS.md); for the end-user manual, see [USAGE_GUIDE.md](USAGE_GUIDE.md).

The repository is split into a Python backend (`backend/app/`) and a Next.js frontend (`frontend/src/`). All code, labels, prompts, reports, and tests are written in English.

## Source tree at a glance

```text
backend/
  app/
    main.py                 FastAPI application entrypoint
    config.py               BENCH_-prefixed settings
    db.py                   Async SQLite persistence
    schemas.py              Shared Pydantic models
    finder_schemas.py       Model Finder request/response models
    api/
      routes.py             Core API router (/api)
      finder_routes.py      Model Finder API router (/api/finder)
    services/
      auth.py               Session tokens and the auth dependency
      discovery.py          Live Ollama and LM Studio model discovery
      lifecycle.py          Strict sequential load/unload manager
      hardware.py           psutil and nvidia-smi telemetry
      inference.py          Streaming inference and tool calls
      finder.py             Hardware-fit scoring and GGUF discovery
    benchmarks/
      mcp_tools.py          In-memory MCP tool sandboxes
      suites.py             Fixed suites, tasks, prompts, and fixtures
      evaluator.py          Deterministic 0-100 scoring
      runner.py             Sequential run execution and SSE events
      advisor.py            "When to Use Each Model" report
      exporter.py           UTF-8 CSV exports
  tests/                    pytest suite
frontend/
  src/
    app/                    App Router entrypoint and global styles
    components/             Dashboard UI components
    lib/                    Types, HTTP client, constants, formatters
```

The quality gates are `python -m pytest backend/tests -q`, `npm --prefix frontend run lint`, and `npm --prefix frontend run build`.

---

## Backend module map

### `backend/app/config.py`

Loads settings from the environment with the `BENCH_` prefix and from `backend/.env`.

| Symbol | Kind | Notes |
| --- | --- | --- |
| `detect_lms_cli()` | function | Returns `shutil.which("lms")`, the executable default install path (`~/.lmstudio/bin/lms.exe` on Windows, `~/.lmstudio/bin/lms` on POSIX), or `lms` when none is found. |
| `detect_ollama_cli()` | function | Returns `shutil.which("ollama")` or the literal `"ollama"`. |
| `detect_unsloth_cli()` | function | Returns `shutil.which("unsloth")` or the literal `"unsloth"`. |
| `BACKEND_ROOT` | constant | `Path(__file__).resolve().parent.parent`, i.e. `backend/`. |
| `Settings` | Pydantic `BaseSettings` class | `env_prefix="BENCH_"`, `env_file=BACKEND_ROOT / ".env"`, `extra="forbid"`. |
| `settings` | module object | Process-wide `Settings()` instance. |

`Settings` fields and defaults:

| Field | Type | Default |
| --- | --- | --- |
| `ollama_base_url` | `str` | `http://localhost:11434` |
| `lmstudio_base_url` | `str` | `http://localhost:1234` |
| `unsloth_base_url` | `str` | `http://localhost:8888` |
| `unsloth_api_key` | `str` | `""` |
| `lms_cli_path` | `str` | `detect_lms_cli()` |
| `ollama_cli_path` | `str` | `detect_ollama_cli()` |
| `unsloth_cli_path` | `str` | `detect_unsloth_cli()` |
| `db_path` | `Path` | `BACKEND_ROOT / "data" / "benchmarks.db"` |
| `cors_origins` | `list[str]` | `http://localhost:3000`, `http://127.0.0.1:3000` |
| `auth_username` | `str` | `""` |
| `auth_password` | `str` | `""` |
| `auth_secret` | `str` | `""` (required when login is enabled; must be at least 32 characters and not a known placeholder) |
| `auth_cookie_name` | `str` | `bench_session` |
| `auth_token_ttl_sec` | `int` | `86400` |

`Settings.auth_enabled` is a property: it is true only when `auth_username.strip()` and `auth_password` are both non-empty. `BENCH_AUTH_SECRET` signs tokens but does not by itself enable authentication.

### `backend/app/db.py`

Async SQLite persistence built on `aiosqlite`.

Column tuples: `RUN_COLUMNS`, `TASK_RESULT_COLUMNS`, `TELEMETRY_COLUMNS`, `RUN_EVENT_COLUMNS`. `UPDATABLE_RUN_FIELDS` is `RUN_COLUMNS` minus `id`; `Database.update_run()` rejects unknown fields.

SQLite tables created by `init_db()`:

| Table | Columns |
| --- | --- |
| `benchmark_runs` | `id TEXT PRIMARY KEY`, `created_at TEXT NOT NULL`, `finished_at TEXT`, `status TEXT NOT NULL`, `mode TEXT NOT NULL`, `selected_models_json TEXT NOT NULL`, `selected_suites_json TEXT NOT NULL`, `selected_tasks_json TEXT NOT NULL DEFAULT '[]'`, `summary_json TEXT`, `error TEXT` |
| `task_results` | `id INTEGER PRIMARY KEY AUTOINCREMENT`, `run_id TEXT NOT NULL`, `model_id TEXT NOT NULL`, `provider TEXT NOT NULL`, `model_key TEXT NOT NULL`, `suite_id TEXT NOT NULL`, `task_id TEXT NOT NULL`, `task_title TEXT`, `category TEXT`, `status TEXT NOT NULL`, `score REAL`, `max_score REAL`, `passed INTEGER NOT NULL DEFAULT 0`, `load_time_ms REAL`, `ttft_ms REAL`, `duration_ms REAL`, `prompt_tokens INTEGER`, `completion_tokens INTEGER`, `total_tokens INTEGER`, `tokens_per_sec REAL`, `peak_ram_mb REAL`, `peak_vram_mb REAL`, `avg_cpu_percent REAL`, `avg_gpu_util_percent REAL`, `raw_output TEXT`, `tool_trace_json TEXT`, `score_breakdown_json TEXT`, `error TEXT`, `created_at TEXT NOT NULL` |
| `telemetry_samples` | `id INTEGER PRIMARY KEY AUTOINCREMENT`, `run_id TEXT NOT NULL`, `model_id TEXT NOT NULL`, `task_id TEXT`, `timestamp TEXT NOT NULL`, `cpu_percent REAL`, `ram_used_mb REAL`, `vram_used_mb REAL`, `gpu_util_percent REAL`, `gpu_temp_c REAL` |
| `run_events` | `id INTEGER PRIMARY KEY AUTOINCREMENT`, `run_id TEXT NOT NULL`, `event TEXT NOT NULL`, `timestamp TEXT NOT NULL`, `data_json TEXT NOT NULL` |

Indexes: `idx_task_results_run_id`, `idx_telemetry_run_id`, `idx_run_events_run_id`.

`Database` methods:

| Method | Purpose |
| --- | --- |
| `__init__(db_path)` | Stores the SQLite path; parent directories are created on connect. |
| `_connect()` | Async context manager yielding an `aiosqlite.Connection` with `Row` factory. |
| `init_db()` | Creates tables and indexes if absent and adds `selected_tasks_json` to older `benchmark_runs` tables. |
| `create_run(...)` | Inserts a run row and returns `run_id`. |
| `update_run(run_id, **fields)` | Updates whitelisted columns; returns whether a row changed. |
| `insert_task_result(result)` | Inserts one row; raises if any `TASK_RESULT_COLUMNS` field is missing. |
| `insert_telemetry_sample(sample)` | Inserts one sample; validates against `TELEMETRY_COLUMNS`. |
| `get_run(run_id)` | Returns one run dictionary or `None`. |
| `list_runs(limit=100)` | Returns newest runs first. |
| `get_run_task_results(run_id)` | Returns all results for a run in insertion order. |
| `get_run_telemetry(run_id, *, model_id=None, task_id=None)` | Returns optional-filtered samples. |
| `insert_run_event(run_id, event, timestamp, data_json)` | Appends a progress event. |
| `get_run_events(run_id)` | Returns persisted events in emission order. |
| `mark_stale_running_runs_interrupted(finished_at, error_msg)` | Marks `running` rows as `interrupted` at startup. |

Module objects: `db = Database(settings.db_path)` and `init_db()` (initializes the process-wide database).

### `backend/app/schemas.py`

Shared Pydantic v2 models. `ProviderType` is `Literal["ollama", "lmstudio"]`.

| Class | Key fields |
| --- | --- |
| `DiscoveredModel` | `id`, `provider`, `model_key`, `display_name`, `model_type` (`"llm"` or `"embedding"`), `params`, `quantization`, `architecture`, `size_bytes`, `max_context_length`, `trained_for_tool_use`, `vision`, `is_loaded`, `capabilities` |
| `HardwareSnapshot` | `timestamp`, `cpu_percent`, `cpu_freq_mhz`, `cpu_cores`, `ram_total_mb`, `ram_used_mb`, `ram_available_mb`, `ram_percent`, `gpu_available`, `gpu_name`, `vram_total_mb`, `vram_used_mb`, `vram_percent`, `gpu_util_percent`, `gpu_temp_c` |
| `ProviderStatus` | `reachable`, `model_count`, `source`, `error` |
| `ModelActionRequest` | `provider`, `model_key` (minimum length 1) |
| `LifecycleStatus` | `loaded_ollama`, `loaded_lmstudio`, `clean` |
| `ModelActionResponse` | `provider`, `model_key`, `action`, `success`, `load_time_ms`, `lifecycle`, `error` |
| `HealthResponse` | `status`, `service`, `timestamp` |
| `LoginRequest` | `username`, `password` |
| `AuthStatusResponse` | `auth_enabled`, `authenticated`, `username` |
| `LoginResponse` | Extends `AuthStatusResponse`; the session token stays in an HttpOnly cookie |
| `BenchmarkTaskInfo` | `id`, `title`, `category`, `uses_tools`, `tool_env` |
| `BenchmarkSuiteInfo` | `id`, `title`, `description`, `task_count`, `tasks` |
| `BenchmarkSuiteListResponse` | `suites`, `total_tasks` |
| `BenchmarkRunCreate` | `mode` (`"full"` or `"custom"`), `model_ids`, `suite_ids`, optional `task_ids` |
| `BenchmarkRunSummary` | `id`, `created_at`, `finished_at`, `status`, `mode`, `selected_models`, `selected_suites`, `selected_tasks`, `summary`, `error`; classmethod `from_row()` decodes JSON columns, including `selected_tasks_json` |
| `LeaderboardResponse` | `generated_at`, `model_count`, `task_count`, `winners`, `profiles` |
| `BenchmarkRunDetail` | Extends `BenchmarkRunSummary` with `task_results` and `report` |
| `BenchmarkCancelResponse` | `run_id`, `cancelled`, `message` |
| `BenchmarkActiveRunResponse` | `active`, `run`, `events` |

### `backend/app/finder_schemas.py`

Models for hardware-fit scoring. `FitTier` is `Literal["full_gpu", "hybrid_gpu_ram", "cpu_tight", "wont_fit"]`.

| Class | Key fields |
| --- | --- |
| `HardwareBudget` | `vram_total_mb`, `vram_free_mb`, `ram_total_mb`, `ram_available_mb`, `recommended_max_model_gb` |
| `InstalledModelFit` | `model_id`, `provider`, `model_key`, `display_name`, `params`, `quantization`, `size_gb`, `estimated_vram_mb`, `estimated_total_mb`, `fit_tier`, `fit_label`, `fit_score`, `trained_for_tool_use`, `max_context_length`, `estimate_source` (`"lms_estimate"` or `"size_heuristic"`), `reason` |
| `InstalledFitResponse` | `hardware`, `budget`, `recommendations` |
| `FinderSearchResult` | `repo_id`, `model_name`, `author`, `downloads`, `likes`, `recommended_quant`, `estimated_size_gb`, `fit_tier`, `fit_label`, `fit_score`, `tool_calling_likely`, `tags`, `lms_install_command`, `reason` |
| `FinderSearchResponse` | `query`, `use_case`, `hardware`, `budget`, `results` |
| `FinderInstallRequest` | `provider` (fixed to `"lmstudio"`), `target`; `validate_target()` rejects anything outside `^[A-Za-z0-9][A-Za-z0-9._:/@-]*$` |
| `FinderInstallJob` | `job_id`, `provider`, `target`, `status` (`"downloading"`, `"completed"`, `"failed"`), `command`, `output_tail`, `error` |

### `backend/app/services/auth.py`

Stateless HMAC-signed session tokens and the FastAPI auth dependency.

| Function | Purpose |
| --- | --- |
| `_sign(payload)` | HMAC-SHA256 over the encoded payload using `settings.auth_secret`. |
| `_encode_payload(claims)` / `_decode_payload(payload)` | Base64url helpers. |
| `create_token(username)` | Builds `base64url(payload).signature` with `sub` and `exp` claims. |
| `verify_token(token)` | Validates signature, expiry, and subject; returns the username or `None`. |
| `verify_credentials(username, password)` | Constant-time comparison with configured credentials. |
| `token_candidates(request)` | Collects tokens from the `bench_session` cookie and `Authorization: Bearer` header, in that order; query strings are never accepted. |
| `authenticated_username(request)` | First valid username among the candidates. |
| `require_auth(request)` | Dependency that allows all requests when auth is off and raises HTTP 401 otherwise. |

### `backend/app/services/discovery.py`

Live model discovery; no model names are hardcoded.

| Symbol | Purpose |
| --- | --- |
| `_LIST_KEYS` | Accepted payload keys when normalizing model lists: `models`, `data`, `instances`, `running`. |
| `_model_list(payload)` | Normalizes API/CLI payloads into a list of mappings. |
| `decode_cli_json(text)` | Parses CLI output that mixes JSON with log lines. |
| `_format_param_count(value)` | Formats counts as `B` or `M`. |
| `ollama_loaded_keys(payload)` | Extracts resident Ollama keys, including tagless variants. |
| `lmstudio_loaded_keys(payload, *, loaded_only=False)` | Extracts resident LM Studio keys from `lms ps` or `/api/v0/models`. |
| `_ollama_details(details, key)` | Reads `/api/show` metadata including context length, capabilities, vision, and tool support. |
| `parse_ollama_models(tags_payload, ps_payload, show_payloads=None)` | Converts `/api/tags`, `/api/ps`, and `/api/show` responses into `DiscoveredModel` objects with IDs like `ollama:<key>`. |
| `parse_lmstudio_models(listing_payload, running_payload)` | Converts `lms ls --json` / `lms ps --json` or API payloads into models with IDs like `lmstudio:<key>`. |
| `run_lms(*args, timeout_sec=5.0)` | Executes the `lms` CLI and returns stdout; raises `RuntimeError` on non-zero exit. |
| `discover_ollama_models()` | Returns `(models, ProviderStatus)` from `/api/tags`, `/api/ps`, and `/api/show`. |
| `_discover_lmstudio_via_api()` | Fallback over `/api/v0/models` then `/v1/models`. |
| `discover_lmstudio_models()` | Tries the CLI, then the HTTP API; reports the winning `source`. |
| `discover_all_models(include_embeddings=False)` | Discovers both providers and optionally drops embedding models. |

### `backend/app/services/lifecycle.py`

`ModelLifecycleManager` guarantees that never more than one model occupies inference memory. Constants: `_RECLAMATION_DELAY_SEC = 0.5`, `_POLL_INTERVAL_SEC = 0.25`. Module object: `lifecycle_manager`.

| Method | Purpose |
| --- | --- |
| `__init__(config=None)` | Uses `settings` unless a test `Settings` is supplied. |
| `_request(method, path, payload=None, *, base_url=None, timeout_sec=5.0)` | Shared HTTP helper. |
| `_ollama_loaded_keys()` / `_lmstudio_loaded_keys()` | Residency queries; both fall back to CLI/API alternatives. |
| `get_loaded_models()` | Returns `LifecycleStatus` with sorted keys and `clean`. |
| `_run_ollama_cli(*args)` | `ollama stop` fallback when the HTTP API fails. |
| `_unload_ollama_once(model_key)` | `POST /api/generate` with `keep_alive: 0`, then CLI fallback. |
| `_force_unload(status)` | Unloads every reported Ollama model and always runs `lms unload --all`. |
| `unload_all(timeout_sec=30.0)` | Repeatedly unloads and polls until clean, then waits for memory reclamation. |
| `load_model(provider, model_key, timeout_sec=120.0)` | Unloads everything, loads one model, polls until resident, and returns elapsed ms. Ollama uses `/api/generate` with `keep_alive: "10m"`; LM Studio uses `lms server status`/`lms server start` then `lms load <key> -y`. |
| `unload_model(provider, model_key)` | Unloads one model and verifies it is no longer resident. |

### `backend/app/services/hardware.py`

Real host telemetry. `_GpuMetrics` is a frozen dataclass with `name`, `vram_total_mb`, `vram_used_mb`, `gpu_util_percent`, `gpu_temp_c`.

| Symbol | Purpose |
| --- | --- |
| `query_nvidia_gpu()` | Runs `nvidia-smi --query-gpu=name,memory.total,memory.used,utilization.gpu,temperature.gpu --format=csv,noheader,nounits`; returns `None` when unavailable. |
| `get_hardware_snapshot()` | Returns a `HardwareSnapshot` using `psutil` for CPU/RAM and the first NVIDIA GPU when present. |
| `HardwareSampler` | Background sampler taking snapshots every `interval_sec` (default `0.5`). |
| `HardwareSampler.sample()` | Takes an immediate snapshot, appends it, and optionally schedules a telemetry write. |
| `HardwareSampler.start()` / `stop()` | Starts/stops the background asyncio task. |
| `HardwareSampler.summary()` | Returns `peak_vram_mb`, `peak_ram_mb`, `avg_cpu_percent`, `avg_gpu_util_percent`. |
| `HardwareSampler.__aenter__` / `__aexit__` | Async context manager that starts and stops sampling. |

Telemetry write failures are logged at debug level and never abort a task. The module calls `psutil.cpu_percent(interval=None)` once at import so later readings are meaningful.

### `backend/app/services/inference.py`

Unified async streaming inference for both providers.

| Symbol | Purpose |
| --- | --- |
| `InferenceResult` | Mutable dataclass: `text`, `tool_calls`, `ttft_ms`, `duration_ms`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `tokens_per_sec`, `tool_mode`, `error`, `chunks`. |
| `_ToolCallingUnsupported` | Internal exception raised on HTTP 400/422 for a native tool request. |
| `estimate_tokens(text)` | Deterministic `(len(text) + 3) // 4` fallback. |
| `normalize_tool_call(raw)` | Normalizes native tool calls to `{name, arguments}`. |
| `parse_prompt_tool_calls(text)` | Extracts `<tool_call>` blocks or a JSON tool-call array from plain text. |
| `wrap_messages_with_tool_prompt(messages, tools)` | Builds the prompt-based tool-calling fallback. |
| `InferenceClient.stream(model, messages, tools=None, *, timeout_sec=300.0)` | Tries native tools, then falls back to prompt-based calls with `tool_mode="prompt_fallback"`. |
| `InferenceClient._request_options(model, messages, tools)` | Ollama uses `/api/chat`; LM Studio uses `/v1/chat/completions` with `tool_choice: "auto"`. |
| `InferenceClient._stream_once(...)` | Parses SSE lines, accumulates LM Studio call fragments by index, measures TTFT/duration, and estimates missing token counts. |

### `backend/app/services/finder.py`

Hardware-fit scoring and GGUF model discovery. Key constants include `_GPU_HEADROOM = 0.85`, `_RAM_HEADROOM = 0.90`, `_ESTIMATE_CACHE_TTL_SEC = 300.0`, `_INSTALL_TIMEOUT_SEC = 900.0`, `_HF_BASE_URL = "https://huggingface.co"`, `_USE_CASE_QUERIES`, `_QUANT_PREFERENCE`, `_QUANT_SCALE`, `_BITS_PER_PARAM`.

| Symbol | Purpose |
| --- | --- |
| `compute_hardware_budget(snapshot)` | Derives `HardwareBudget`; with a GPU it targets 85% of free VRAM, otherwise 60% of available RAM. |
| `parse_lms_estimate(output)` | Parses `lms load --estimate-only` output into VRAM MB, total MB, and verdict. |
| `classify_fit(estimated_total_mb, budget, *, prefer_tools=False, tool_capable=None)` | Returns `(fit_tier, fit_label, fit_score, reason)` for one of the four `FitTier` values. |
| `_get_lms_estimate(model_key)` | Cached LM Studio estimate or `None`. |
| `get_installed_model_fit()` | Ranks all installed non-embedding models; returns `InstalledFitResponse`. |
| `search_downloadable_models(query="", use_case="all", limit=15)` | Searches Hugging Face GGUF models and scores them against the live budget; limit is clamped to 1-50. |
| `_recommended_quant(quants)` / `_quant_scale(quant)` | Picks a quantization and estimates its size. |
| `_create_install_process(target)` | Starts `lms get <target> --gguf -y`. |
| `InstallJobManager` | Tracks background downloads with a bounded output tail. |
| `InstallJobManager.start_install(target)` | Validates the target and returns an initial `FinderInstallJob`. |
| `InstallJobManager.get_job(job_id)` / `wait_for_job(job_id)` | Snapshot and await helpers. |
| `install_job_manager` | Module object used by the finder router. |

### `backend/app/benchmarks/mcp_tools.py`

Deterministic in-memory MCP sandboxes. `ToolSpec` is a frozen dataclass with `name`, `description`, `parameters`, and `schema()` returning an OpenAI function schema. `Handler` is the callable alias for tool implementations.

| Class / function | Purpose |
| --- | --- |
| `ToolEnvironment` | Base class with `register(spec, handler)`, `tools`, `tool_names`, `has_tool(name)`, and `async execute(name, arguments=None)`. Unknown tools and bad arguments return `{"ok": False, "error": ...}` instead of raising. |
| `SiteAnalyticsMcpEnv` | Environment name `site_analytics`. SEO tools: `seo_get_page_audit`, `seo_get_keyword_rankings`, `seo_check_core_web_vitals`, `seo_get_internal_links`, `seo_update_meta_tags`. GA tools: `ga_get_traffic_overview`, `ga_get_landing_pages`, `ga_get_conversion_funnel`, `ga_compare_periods`. Class data: `PAGES`, `KEYWORDS`, `INTERNAL_LINKS`, `TRAFFIC`, `LANDING_PAGES`, `FUNNELS`. `page_state(url)` returns a deep copy for verification. |
| `MultiToolEnv` | Environment name `multi_tool`. Ten tools: `crm_lookup_customer`, `billing_check_invoice`, `ga_query_funnel`, `seo_audit_page`, `cms_publish_post`, `email_send_campaign`, `calendar_schedule_review`, `slack_post_alert`, `db_run_readonly_query`, `webhook_dispatch`. Exposes `VALID_TABLES`, `TABLE_COLUMNS`, and mutable `state`. The read-only SQL tool returns a `schema_hint` so models can recover from an invalid table. |
| `BlenderMcpEnv` | Environment name `blender_mcp`. Zero-install in-memory Blender scene seeded from `INITIAL_STATE` (`ProductStage`, `CYCLES`, 1920x1080, frames 1-120); `scene_state()` returns a detached copy. Six tools: `blender_get_scene_info`, `blender_create_object`, `blender_set_material`, `blender_set_camera_and_light`, `blender_animate_keyframe`, `blender_render_preview`. No external Blender install. |
| `build_environment(name)` | Factory for `"site_analytics"`, `"multi_tool"`, and `"blender_mcp"`. |

### `backend/app/benchmarks/suites.py`

Fixed suites and prompts shared by every evaluated model.

Tool tuples: `SEO_MCP_TOOLS`, `GA_MCP_TOOLS`, `MULTI_TOOLS`, `BLENDER_MCP_TOOLS`. Fixture: `BUGGY_RATE_LIMITER` (a defective `SlidingWindowRateLimiter`).

Dataclasses:

| Class | Fields |
| --- | --- |
| `BenchmarkTask` | `id`, `title`, `category`, `suite_id`, `prompt`, `tool_env`, `tools`, `required_tools`, `max_turns`, `fixture`, `system1_payload`; property `uses_tools`. |
| `BenchmarkSuite` | `id`, `title`, `description`, `tasks`. |

Prompt constants: `SEO_AUDIT_PROMPT`, `GA_MONITORING_PROMPT`, `SEO_ARTICLE_PROMPT`, `CODING_BUGFIX_PROMPT`, `CODING_UI_PROMPT`, `ARCHITECTURE_PROMPT`, `IDEATION_PROMPT`, `MULTI_TOOL_PROMPT`, `THREEJS_GSAP_CARD_PROMPT`, `THREEJS_GSAP_STAGE_PROMPT`, `BLENDER_MCP_SCENE_PROMPT`.

`SUITES` contains six suites and fourteen tasks:

| Suite id | Task ids |
| --- | --- |
| `seo_analytics_mcp` | `seo_mcp_audit`, `ga_mcp_monitoring`, `seo_article_writing` |
| `coding_engineering` | `coding_bug_fix`, `coding_ui_component`, `coding_architecture_plan` |
| `ideation` | `ideation_growth` |
| `multi_tool_orchestration` | `multi_tool_chain` |
| `system1_decisions` | `s1_noul_policy_triage`, `s1_choice_intent_routing`, `s1_score_severity_grading` |
| `scene_3d_blender` | `threejs_gsap_card`, `threejs_gsap_stage`, `blender_mcp_scene` |

The `scene_3d_blender` tasks use categories `scene_3d_web` (the two Three.js + GSAP code tasks) and `blender_mcp` (the tool-driven scene).

Functions: `all_tasks()`, `get_suite(suite_id)`, `get_task(task_id)`, `select_tasks(suite_ids, task_ids=None)` (non-empty `task_ids` take precedence over `suite_ids`), `suite_summaries()`.

### `backend/app/benchmarks/evaluator.py`

Deterministic scoring. `PASS_THRESHOLD = 60.0`. `Evaluation` is a `NamedTuple` of `score`, `max_score`, `passed`, `breakdown`.

| Symbol | Purpose |
| --- | --- |
| `evaluate(task, output, tool_trace=None, environment=None)` | Dispatches by `task.id` to a dedicated scorer, falling back to `_evaluate_generic`; clamps the score to 0-max and applies the pass threshold. |
| `extract_code_blocks(text, language=None)` | Extracts fenced blocks by language tag. |
| `_calls(trace, name)`, `_arg(call, key, default="")`, `_result(call)` | Trace inspection helpers. |
| `_ground_truth(trace, environment)` / `_grounding_ratio(output, trace, environment)` | Collect values actually shown by tools and score numeric grounding. |
| `_RATE_LIMITER_TESTS` / `_run_rate_limiter_tests(code)` | Executes candidate Python in a fresh isolated subprocess with a five-second timeout. |
| `_evaluate_bug_fix` | Parses the `python` block, checks the public API, and runs five behavioral tests. |
| `_evaluate_seo_audit` | Checks required tools, a valid `seo_update_meta_tags` mutation, expected figures, topics, and grounding. |
| `_evaluate_ga_monitoring` | Checks GA tools, periods, funnels, figures, and grounding. |
| `_evaluate_seo_article` | Checks H1/H2, meta lines, approved links, word count, FAQPage JSON-LD, and grounding. |
| `_evaluate_ui_component` | Checks a `tsx` block, typed props, ARIA attributes, responsive and dark classes, and self-contained imports. |
| `_evaluate_architecture_plan` | Checks six named sections, SQL, JSON, numeric policy, the sequential guarantee, and length. |
| `_evaluate_ideation` | Checks numbered experiments, labeled fields, distinct names, numbers, and word count. |
| `_evaluate_multi_tool` | Checks required tools, parameters, SQL error recovery, scheduled/posted actions, figures, and grounding. |
| `_evaluate_threejs_gsap_card` | Extracts a web code block and checks Three.js scene/camera/renderer/mesh/light, GSAP tween/timeline with duration/ease/transform, and render-loop, resize, and cleanup hooks. |
| `_evaluate_threejs_gsap_stage` | Checks code depth, distinct primitives, group/lighting/controls, raycast picking and feedback, GSAP timeline camera and mesh transitions, and cleanup hooks. |
| `_evaluate_blender_mcp` | Checks all six Blender tool calls, live `BlenderMcpEnv.scene_state()` mutations (objects, bound material, camera target, keyframes, render), summary terms, and numeric grounding. |
| `_evaluate_generic` | Word-count fallback for newly added tasks without a dedicated scorer. |

### `backend/app/benchmarks/runner.py`

Strictly sequential execution and live SSE progress. `TERMINAL_EVENTS = {"run_completed", "run_failed", "run_cancelled"}`. `RunConflictError` is raised when a second run starts while one is active. `BenchmarkEvent` has `event`, `run_id`, `timestamp`, `data`, and `to_sse()`.

`BenchmarkRunner` public surface:

| Member | Purpose |
| --- | --- |
| `__init__(*, database=None, inference=None, lifecycle=None, discover=None)` | Dependency injection points for tests; defaults are the module singletons. |
| `active_run_id` | Property returning the current run id. |
| `start_run(mode="full", model_ids=None, suite_ids=None, task_ids=None)` | Validates mode, suites, and task ids, selects models, stores `selected_tasks_json`, creates a run row, and launches `_execute` in the background. |
| `cancel_run(run_id)` | Cooperative cancellation flag; returns whether the run was active. |
| `subscribe(run_id)` | Async iterator that replays buffered events then yields live events until a terminal event. |
| `event_stream(run_id)` | Serializes `subscribe()` output as SSE strings. |
| `get_run`, `list_runs`, `get_task_results` | Read-through helpers to `Database`. |
| `get_active_run_state()` | Returns `active`, the hydrated run detail, and replayable events for a reconnecting tab. |

Internal flow: `_execute()` loops models sequentially, emits `model_loading` / `model_loaded` / `model_error` / `model_unloading` / `model_unloaded`, runs each task via `_run_task()`, and always unloads and verifies memory. `_run_task()` samples hardware, invokes `_run_tool_task()` for tool tasks or `InferenceClient.stream()` otherwise, evaluates the output, inserts the task row, and emits `task_started` / `task_completed`. `_run_tool_task()` executes up to `task.max_turns` turns against the environment built from `_environment_factories` (`site_analytics`, `multi_tool`, `blender_mcp`) and records `{turn, tool, arguments, result}` in the trace. Module object: `benchmark_runner`.

### `backend/app/benchmarks/advisor.py`

Builds the "When to Use Each Model" report.

| Symbol | Purpose |
| --- | --- |
| `CATEGORY_GROUPS` | Maps winner keys to task categories: `best_seo_analytics_mcp`, `best_coding_bugfix`, `best_ui_planning`, `best_ideation`, `best_multi_tool`, `best_3d_blender` (`scene_3d_web` + `blender_mcp`), `best_system1_decisions`. |
| `CATEGORY_LABELS` | Human-readable names for task and winner categories. |
| `load_latest_results(database, limit_runs=50)` | Newest result per `(model_id, task_id)` across recent runs. |
| `build_report(task_results, models=None)` | Produces `generated_at`, `model_count`, `task_count`, `winners`, and `profiles`. Winners also include `best_overall`, `fastest_model`, and `lightest_footprint`; each profile includes `when_to_use`, strengths, weaknesses, pass rate, speed, and memory figures. |
| `winner_for(report, key, model_id)` | Checks whether a model holds a given winner title. |

### `backend/app/benchmarks/exporter.py`

UTF-8 CSV and Frontier LLM AI Review Markdown exports. `RUN_HEADER` and `LEADERBOARD_HEADER` define column order; `WINNER_TAGS` lists the winner keys emitted as tags, including `best_3d_blender`.

| Function | Purpose |
| --- | --- |
| `export_run_csv(run, task_results, profiles=())` | One row per task result, including `when_to_use` and error fields. |
| `export_leaderboard_csv(report)` | One row per leaderboard profile, including category scores, winner tags, and advice. |
| `export_run_ai_review(run, task_results, report, *, hardware=None, telemetry_samples=())` | Forensic Markdown audit packet with host specs, verbatim prompts, timings, telemetry ranges, tool traces, score breakdowns, and raw outputs. |
| `csv_field(value)` | Compact JSON serialization of nested values for one CSV cell. |

### `backend/app/api/routes.py`

`router = APIRouter(prefix="/api")`. Every endpoint except the auth and health endpoints declares `dependencies=[Depends(require_auth)]`.

| Method | Path | Function | Notes |
| --- | --- | --- | --- |
| `GET` | `/api/health` | `health` | Liveness; no auth. |
| `GET` | `/api/auth/me` | `auth_me` | Reports `auth_enabled`, `authenticated`, `username`. |
| `POST` | `/api/auth/login` | `auth_login` | Verifies credentials when enabled, sets the `bench_session` cookie, returns a token. |
| `POST` | `/api/auth/logout` | `auth_logout` | Deletes the cookie. |
| `GET` | `/api/hardware/current` | `hardware_current` | Live snapshot. |
| `GET` | `/api/models` | `models` | Query params `refresh` and `include_embeddings`; cached for 30 seconds (`_DISCOVERY_CACHE_TTL_SEC`). |
| `GET` | `/api/lifecycle/status` | `lifecycle_status` | Resident models. |
| `POST` | `/api/models/load` | `load_model` | `ModelActionRequest` body. |
| `POST` | `/api/models/unload` | `unload_model` | `ModelActionRequest` body. |
| `POST` | `/api/models/unload-all` | `unload_all_models` | Releases both providers. |
| `GET` | `/api/benchmarks/suites` | `benchmark_suites` | Fixed suites and total task count. |
| `POST` | `/api/benchmarks/runs` | `create_benchmark_run` | 201 on success, 409 for `RunConflictError`, 400 for invalid input. |
| `GET` | `/api/benchmarks/runs` | `list_benchmark_runs` | Query param `limit` (default 100). |
| `GET` | `/api/benchmarks/runs/active` | `active_benchmark_run` | Reconnection payload. |
| `GET` | `/api/benchmarks/runs/{run_id}` | `get_benchmark_run` | 404 when missing. |
| `GET` | `/api/benchmarks/runs/{run_id}/stream` | `stream_benchmark_run` | `text/event-stream`; 404 when missing. |
| `POST` | `/api/benchmarks/runs/{run_id}/cancel` | `cancel_benchmark_run` | Cooperative cancellation. |
| `GET` | `/api/benchmarks/runs/{run_id}/export.csv` | `export_benchmark_run_csv` | Attachment `benchmark-run-<run_id>.csv`. |
| `GET` | `/api/benchmarks/runs/{run_id}/export-ai-review` | `export_benchmark_run_ai_review` | Markdown attachment `ai-review-run-<run_id>.md`. |
| `GET` | `/api/benchmarks/leaderboard` | `benchmark_leaderboard` | Uses `load_latest_results()` and `build_report()`. |
| `GET` | `/api/benchmarks/leaderboard/export.csv` | `export_leaderboard_csv_endpoint` | Attachment `benchmark-leaderboard.csv`. |

### `backend/app/api/finder_routes.py`

`router = APIRouter(prefix="/api/finder", tags=["finder"], dependencies=[Depends(require_auth)])`.

| Method | Path | Function | Notes |
| --- | --- | --- | --- |
| `GET` | `/api/finder/installed-fit` | `installed_fit` | Calls `finder.get_installed_model_fit()`. |
| `GET` | `/api/finder/search` | `search` | Query params `q`, `use_case` (default `all`), `limit` (default 15). |
| `POST` | `/api/finder/install` | `install` | 202; `FinderInstallRequest` body. |
| `GET` | `/api/finder/install/{job_id}` | `install_status` | 404 for an unknown job. |

### `backend/app/main.py`

Creates `app = FastAPI(title="AI Local Bench API", version="1.2.0", ...)`. The `lifespan(_app)` hook calls `init_db()` and `db.mark_stale_running_runs_interrupted(...)` with the message `Run interrupted by server restart`. CORS middleware uses `settings.cors_origins` with credentials and allows methods `GET`, `POST`, `OPTIONS` and headers `Content-Type`, `Authorization`, `X-CSRF-Token`. Both `router` and `finder_router` are included.

---

## Frontend module map

The frontend is a single Next.js App Router page: `frontend/src/app/page.tsx` renders `Dashboard`; `frontend/src/app/layout.tsx` and `frontend/src/app/globals.css` provide the shell and theme. API requests default to same-origin `/api` calls rewritten by Next.js to `BENCH_BACKEND_ORIGIN` (`http://127.0.0.1:8000` by default), with an optional `NEXT_PUBLIC_API_BASE` override.

### `frontend/src/lib/types.ts`

TypeScript mirror of the FastAPI contracts. Exported types and interfaces: `ProviderType`, `ModelType`, `DiscoveredModel`, `HardwareSnapshot`, `ProviderStatus`, `LifecycleStatus`, `ModelActionRequest`, `ModelActionResponse`, `HealthResponse`, `BenchmarkTaskInfo`, `BenchmarkSuiteInfo`, `BenchmarkSuiteListResponse`, `RunMode`, `RunCreateRequest`, `RunSummary`, `BenchmarkRunSummary`, `CategoryWinner`, `ModelProfile`, `LeaderboardResponse`, `ToolCallTrace`, `TaskResultRow`, `BenchmarkRunDetail`, `BenchmarkCancelResponse`, `ModelsResponse`, `BenchmarkEventName`, `BenchmarkEventData`, `BenchmarkEvent`, `AuthStatus`, `LoginRequest`, `LoginResponse`, `ActiveRunResponse`, `FitTier`, `HardwareBudget`, `InstalledModelFit`, `InstalledFitResponse`, `FinderSearchResult`, `FinderSearchResponse`, `FinderInstallRequest`, `FinderInstallJob`.

`BenchmarkEventName` lists `model_loading`, `model_loaded`, `task_started`, `task_completed`, `model_unloading`, `model_unloaded`, `model_error`, `run_completed`, `run_failed`, `run_cancelled`.

### `frontend/src/lib/api.ts`

Typed HTTP client. `API_BASE` is exported for display; `BENCHMARK_EVENT_NAMES` mirrors the event names above. Requests are same-origin by default through the Next.js `/api` rewrite and rely on the HttpOnly session cookie; `onAuthExpired()` dispatches `bench:auth-expired` on a protected 401, and mutating requests send `X-CSRF-Token` from the `bench_csrf` cookie. CSV links and `EventSource` URLs never contain a token. `ApiError` normalizes failures, including the `"The backend service is unreachable."` case.

Exported calls:

| Function | Endpoint |
| --- | --- |
| `getHealth()` | `GET /api/health` |
| `getHardwareCurrent()` | `GET /api/hardware/current` |
| `getLifecycleStatus()` | `GET /api/lifecycle/status` |
| `getModels(refresh, includeEmbeddings)` | `GET /api/models` |
| `loadModel(request)` / `unloadModel(request)` / `unloadAllModels()` | `/api/models/load`, `/api/models/unload`, `/api/models/unload-all` |
| `getSuites()` | `GET /api/benchmarks/suites` |
| `startBenchmarkRun(request)` | `POST /api/benchmarks/runs` |
| `listRuns(limit)` | `GET /api/benchmarks/runs` |
| `getRunDetail(runId)` | `GET /api/benchmarks/runs/{run_id}` |
| `getActiveRun()` | `GET /api/benchmarks/runs/active` |
| `cancelRun(runId)` | `POST /api/benchmarks/runs/{run_id}/cancel` |
| `getLeaderboard()` | `GET /api/benchmarks/leaderboard` |
| `getRunCsvUrl(runId)` / `getLeaderboardCsvUrl()` | The two `export.csv` endpoints |
| `getRunAiReviewUrl(runId)` / `getRunAiReviewText(runId)` | `GET /api/benchmarks/runs/{run_id}/export-ai-review` |
| `getAuthMe()` / `login(credentials)` / `logout()` | `/api/auth/me`, `/api/auth/login`, `/api/auth/logout` |
| `getInstalledFit()` | `GET /api/finder/installed-fit` |
| `searchModels(query, useCase, limit)` | `GET /api/finder/search` |
| `startModelInstall(request)` / `getInstallJob(jobId)` | `/api/finder/install`, `/api/finder/install/{job_id}` |
| `subscribeRunStream(runId, onEvent, onError)` | `EventSource` for `/api/benchmarks/runs/{run_id}/stream`, returning a cleanup function |

### `frontend/src/lib/constants.ts`

`CATEGORY_KEYS` (thirteen keys, including `scene_3d_web`, `blender_mcp`, and the three System 1 keys `system1_noul`, `system1_choice`, `system1_score`), `CATEGORY_LABELS`, `categoryLabel(key)`, `WinnerCardDefinition`, `WINNER_CARDS` (ten winner cards, including `best_3d_blender`), `LIFECYCLE_PHASES` (`Unloading previous`, `Loading model`, `Running tasks`, `Releasing memory`), and `TERMINAL_EVENTS`.

### `frontend/src/lib/format.ts`

Display helpers: `num`, `compact`, `integer`, `mbToGb`, `bytesToGb`, `percent`, `duration`, `timestamp`, `shortId`, `parseJson`, `clampPercent`, `scoreTone`, and the `Tone` type (`good`, `warn`, `bad`, `neutral`). Invalid or missing values render as an en dash.

### `frontend/src/components/`

| Component | Responsibility |
| --- | --- |
| `Dashboard.tsx` | Shell, auth discovery, backend health polling (5 s), active-run reconnection, sign-out, and the five-tab navigation (`models`, `live`, `finder`, `comparison`, `history`). |
| `HardwareStrip.tsx` | Live hardware and residency strip; polls `/api/hardware/current` and `/api/lifecycle/status` every 2 s, with an "Unload All Models" action. |
| `ModelsTab.tsx` | Model search/filter, load and unload buttons, model selection (`Select All Models`, `Untested Only`, `Clear`), per-suite and per-task test selection with `Select All Tests` / `Clear Tests` and indeterminate suite checkboxes, and the Full/Custom run buttons calling `startBenchmarkRun()` with `suite_ids` and `task_ids`. |
| `LiveMonitorTab.tsx` | SSE progress view: lifecycle phases, progress meter, live event feed, streaming task cards, run picker, and cooperative "Cancel Run". `hydrateFromEvents()` restores state after a tab reopen. |
| `ModelFinderTab.tsx` | Hardware budget, installed-fit ranking, GGUF search with use-case filters, `lms get` install jobs polled every 2 s, copyable install command, and "Benchmark Top Fits". |
| `ComparisonTab.tsx` | Global vs historical run scope, winner cards, "When to Use Each Model" advisor cards, category score matrix, and the Export CSV link. |
| `HistoryTab.tsx` | Run table with mode, status, average score, pass rate, per-run CSV link, "Inspect tasks", and "View Report". |
| `TaskDetailDrawer.tsx` | Modal task inspector: telemetry, score breakdown, "MCP / Multi-Tool call trace" with arguments and results, and raw model output. |
| `LoginScreen.tsx` | Username/password form calling `login()`; clarifies that credentials come from `backend/.env`. |
| `ui.tsx` | Shared primitives: `Card`, `CardHeader`, `Pill`, `StatusDot`, `Meter`, `Metric`, `Button`, `Spinner`, `EmptyState`, `ErrorNote`, `InlineNote`, and `focusRing`. |

---

## Developer guides

### Add a new fixed benchmark suite or task

1. Open `backend/app/benchmarks/suites.py`. Write a prompt constant (English) or reuse an existing one, then create a `BenchmarkTask` with a unique `id`, `title`, `category`, the matching `suite_id`, the prompt, and optionally `tool_env`, `tools`, `required_tools`, `max_turns`, and `fixture`.
2. Add the task to a `BenchmarkSuite.tasks` tuple (or create a new `BenchmarkSuite` and append it to `SUITES`). Keep the suite and task IDs stable: they are stored in `benchmark_runs.selected_suites_json`, `benchmark_runs.selected_tasks_json`, and `task_results.task_id`.
3. Add a scorer in `backend/app/benchmarks/evaluator.py` named `_evaluate_<short_name>` and register it in the `handlers` dictionary inside `evaluate()` using the exact task `id`. Return `(score, max_score, breakdown)`; `evaluate()` clamps and applies `PASS_THRESHOLD`. If you skip this step, `_evaluate_generic` scores by word count.
4. If the task uses tools, set `tool_env` to an environment name that exists in `build_environment()` (see the next guide) and list only tool names that environment registers.
5. Update labels and aggregations:
   - `backend/app/benchmarks/advisor.py`: add category keys to `CATEGORY_GROUPS` or `CATEGORY_LABELS` when a new category should produce a winner card.
   - `frontend/src/lib/constants.ts`: add the category to `CATEGORY_KEYS` and `CATEGORY_LABELS`, and add a `WINNER_CARDS` entry when you add a winner key.
   - `docs/BENCHMARKS.md`: describe the task and its rubric.
6. Run the gates: `python -m pytest backend/tests -q`, `npm --prefix frontend run lint`, and `npm --prefix frontend run build`. Because the suite baseline changes, re-run existing models after the change.

### Add a custom MCP tool sandbox

1. In `backend/app/benchmarks/mcp_tools.py`, subclass `ToolEnvironment` and call `super().__init__("<environment_name>")` with a stable identifier. Store immutable fixture data in class-level constants and deep-copy it in `__init__` so each run starts from the same state; `SiteAnalyticsMcpEnv` and `MultiToolEnv` are the models to follow.
2. Define each tool with `ToolSpec(name, description, parameters)` and register it with `self.register(spec, handler)`. Use `_schema()` and `_string_property()` for JSON schemas. Handlers accept a single `arguments` dict and return a JSON-serializable dict with an `ok` field; `ToolEnvironment.execute()` already converts `KeyError`, `TypeError`, and `ValueError` into error payloads.
3. Register the environment in `build_environment(name)` so `runner.py` can construct it. If the name is new, add a factory entry to `BenchmarkRunner._environment_factories` in `backend/app/benchmarks/runner.py`.
4. In `suites.py`, set the task's `tool_env` to your environment name and list the registered names in `tools` and `required_tools`. Set `max_turns` high enough for multi-step recovery.
5. In `evaluator.py`, inspect the trace with `_calls(trace, "<tool_name>")`, `_arg(call, key)`, and `_result(call)`. For numeric claims, use `_grounding_ratio(output, trace, environment)`; add any fixture constants to `_ground_truth()` if the environment uses different attribute names than `PAGES`, `KEYWORDS`, `TRAFFIC`, `LANDING_PAGES`, or `FUNNELS`.
6. No inference changes are needed for native tool calling: `InferenceClient.stream()` sends the environment schemas through `/api/chat` (Ollama) or `/v1/chat/completions` (LM Studio) and falls back to `<tool_call>` prompts if the provider rejects native calls. Add a regression test under `backend/tests/`.

### Extend provider discovery

1. Add the provider name to `ProviderType` in `backend/app/schemas.py` and to `ProviderType` in `frontend/src/lib/types.ts`.
2. In `backend/app/services/discovery.py`, write a parser that returns `DiscoveredModel` objects with `id` prefixed by `<provider>:<model_key>` and a discovery function returning `(list[DiscoveredModel], ProviderStatus)`. Reuse `_model_list()` and `decode_cli_json()` where possible, then include the new discovery function in `discover_all_models()`.
3. Teach `backend/app/services/lifecycle.py` how to report residency, unload, and load the provider. Add the corresponding methods to `ModelLifecycleManager` and make `_force_unload()` cover it, so the strict sequential guarantee continues to hold. `unload_all()` must observe a clean state before a load proceeds.
4. Add routing in `backend/app/services/inference.py`: extend `_request_options()` with the provider's chat endpoint and teach `_stream_once()` to parse that provider's stream shape, tool calls, and token counts. Keep `InferenceResult` as the normalized output.
5. Add endpoints, settings, and models where needed: `backend/app/config.py` for URLs/CLI paths, `backend/app/api/routes.py` for any provider-specific endpoint, and `frontend/src/lib/api.ts` plus the relevant component for UI actions.
6. Update tests and docs: add discovery fixtures to `backend/tests/`, describe the provider in [ARCHITECTURE.md](ARCHITECTURE.md) and [USAGE_GUIDE.md](USAGE_GUIDE.md), and keep the provider status chips in `ModelsTab.tsx` accurate.

---

## Frontend tooling

- `frontend/package.json` declares the MIT license, repository, author and `engines.node >= 20.19.0`. The lockfile root version is kept in sync with the package version.
- Lint uses `eslint-config-next` plus the full `eslint-plugin-jsx-a11y` recommended rule set; scrollable table regions are allowed `tabIndex` so keyboard users can reach hidden columns.
- `npm run typecheck` runs `tsc --noEmit` independently of `next build`.
- Polling loops in the dashboard pause while `document.hidden` and refresh immediately when the tab becomes visible. Numeric formatters are cached by decimal digits.
- TypeScript is intentionally held on the 5.x line: `eslint-config-next@16.5.1` declares a peer range of `>=4.8.4 <6.1.0`, so the TypeScript 7 major is deferred until that dependency supports it. ESLint is held on 9.x because `eslint-plugin-jsx-a11y@6.10.2` declares `eslint ^3 … ^9`; this is required for the a11y rules.

## Conventions and verification

- All model identifiers, telemetry, and benchmark results come from live providers or the host; never add hardcoded model lists or fake metrics.
- Only one model may occupy inference memory. Any new execution path must unload first and verify a clean lifecycle afterwards.
- Keep modules small, typed, and free of dead code or placeholder stubs.
- Never commit `backend/.env`; it contains local credentials.
- Verification commands from the repository root:

```powershell
python -m pytest backend/tests -q
npm --prefix frontend run lint
npm --prefix frontend run build
```
