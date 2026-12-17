# Architecture

This document describes how AI Local Bench is put together. It covers the backend, frontend, storage, model lifecycle, telemetry, authentication, live progress, and the Hardware-Fit Model Finder.

For the benchmark tasks and scoring rules, see [BENCHMARKS.md](BENCHMARKS.md).

## Overview

The tool is a local-only full-stack application. Nothing is sent to an external benchmarking service.

| Layer | Technology | Default address |
| --- | --- | --- |
| Backend | Python 3.12+, FastAPI, SQLite via `aiosqlite` | `http://127.0.0.1:8000` |
| Frontend | Next.js 16+ (App Router), TypeScript, Tailwind CSS | `http://127.0.0.1:3000` |
| Model providers | Ollama HTTP API plus `ollama` CLI, LM Studio HTTP API plus `lms` CLI, Unsloth Studio HTTP API | `http://localhost:11434`, `http://localhost:1234`, `http://localhost:8888` |
| Telemetry | `psutil` and `nvidia-smi` | host machine |

Both servers bind to loopback. Browser access is limited to the configured CORS origins, `http://localhost:3000` and `http://127.0.0.1:3000` by default.

```text
Next.js dashboard  --HTTP/SSE-->  FastAPI  --HTTP/CLI-->  Ollama / LM Studio / Unsloth Studio
       |                             |
       |                             +--> SQLite (runs, results, telemetry)
       +--> live CPU/RAM/GPU <------+   (psutil, nvidia-smi)
```

## Backend layout

- `backend/app/main.py` creates the FastAPI app, initializes SQLite in the lifespan hook, and applies CORS middleware.
- `backend/app/config.py` holds `BENCH_` prefixed settings: provider URLs, CLI paths, database path, and CORS origins.
- `backend/app/api/routes.py` exposes `/api/health`, hardware, discovery, lifecycle, benchmark, leaderboard, export, finder, and session endpoints.
- `backend/app/services/discovery.py` queries live provider endpoints and CLIs. Embedding models are hidden unless requested.
- `backend/app/services/lifecycle.py` owns loading, unloading, and the clean-state check across both providers.
- `backend/app/services/hardware.py` samples CPU, RAM, and GPU metrics.
- `backend/app/services/inference.py` streams completions and tool calls from the selected provider.
- `backend/app/benchmarks/` contains the fixed suites, MCP tool sandboxes, sequential runner, deterministic evaluator, advisor, and CSV exporter.
- `backend/app/db.py` manages the SQLite schema and reads and writes runs, task results, and telemetry samples.

Discovery responses are cached for a short period. A `refresh` query parameter on `/api/models` forces a new discovery pass, and provider reachability is reported alongside the model list. No model names are hardcoded.

## Strict sequential memory lifecycle

Two models must never share inference memory. The runner processes models one at a time, and every model follows this lifecycle:

```text
unload_all -> verify clean -> load one model -> sample + run tasks -> unload_all -> verify clean
```

In detail:

1. **`unload_all`**: before a model is loaded, the lifecycle manager unloads every model from Ollama, LM Studio, and active Unsloth Studio sessions.
2. **Verify clean**: `get_loaded_models()` reports the residency state. The lifecycle is clean when no model remains loaded in any active provider.
3. **Load**: `load_model(provider, model_key)` loads exactly one selected model and records the load time.
4. **Sample and run**: a `HardwareSampler` starts, all selected tasks run serially against that model, then the sampler stops.
5. **`unload_all` again**: the runner releases everything in a `finally` block, including after task errors or cancellation.
6. **Verify clean again**: the resulting `model_unloaded` SSE event carries `clean` and any unload error. A failure is recorded in the run summary.

A failed model does not abort the whole run. Its error is emitted, memory is still released, and the runner advances to the next model only after the cleanup step. Cancellation is cooperative: `cancel_run()` sets a flag, and the runner stops after the current task so cleanup is not skipped. The API returns HTTP 409 if a second run is requested while one is active.

## Benchmark execution

`POST /api/benchmarks/runs` accepts a `mode` of `full` (all discovered LLM models) or `custom` (explicit `model_ids` and `suite_ids`). It also accepts optional `task_ids`: when non-empty, those exact tasks are selected and `suite_ids` is ignored by task selection. Unknown suite or task ids are rejected with HTTP 400. The runner resolves the model list from live discovery, creates a SQLite run row with a UUID, and stores `selected_models_json`, `selected_suites_json`, and `selected_tasks_json` before executing in a background asyncio task. Run summaries decode the last column back into `selected_tasks`.

For each task:

1. `task_started` is emitted.
2. The hardware sampler begins taking snapshots every 0.5 seconds.
3. Tool tasks run against an in-memory MCP environment for `site_analytics`, `multi_tool`, or `blender_mcp`. Other tasks send the prompt and fixture to the inference client.
4. The evaluator produces a bounded 0 to 100 score, a pass flag, and a breakdown stored with the result.
5. `task_completed` carries the score, pass flag, and timing data.

Token counts, time to first token, duration, tokens per second, peak RAM and VRAM, and average CPU and GPU utilization are stored with each task result.

### 3D and Blender MCP suite

`scene_3d_blender` adds three tasks without adding a provider dependency:

| Task id | Category | Tool environment |
| --- | --- | --- |
| `threejs_gsap_card` | `scene_3d_web` | none (small code task) |
| `threejs_gsap_stage` | `scene_3d_web` | none (medium code task) |
| `blender_mcp_scene` | `blender_mcp` | `blender_mcp` |

`BlenderMcpEnv` in `backend/app/benchmarks/mcp_tools.py` is a zero-install in-memory Blender MCP sandbox: it starts from a fixed `ProductStage` scene and registers `blender_get_scene_info`, `blender_create_object`, `blender_set_material`, `blender_set_camera_and_light`, `blender_animate_keyframe`, and `blender_render_preview`. `build_environment("blender_mcp")` creates a fresh copy per run, and `BenchmarkRunner._environment_factories` maps the environment name to that factory. `evaluate()` scores the tool trace and the mutated `scene_state()`; no external Blender executable is installed or contacted. The `best_3d_blender` advisor winner groups the `scene_3d_web` and `blender_mcp` categories.

## Hardware telemetry

`get_hardware_snapshot()` reads CPU percentage and frequency, logical core count, RAM totals and usage from `psutil`. It queries the first NVIDIA GPU through `nvidia-smi` with a short timeout and a CSV query for name, VRAM total and used, GPU utilization, and temperature. Missing `nvidia-smi` produces `gpu_available: false` and null GPU fields rather than an error.

During a run, `HardwareSampler` collects snapshots at 0.5 second intervals and records them in SQLite. Its summary reports `peak_vram_mb`, `peak_ram_mb`, `avg_cpu_percent`, and `avg_gpu_util_percent`. Telemetry failures are logged at debug level and never abort a benchmark task.

## Session authentication

The backend reads authentication settings from the environment with the `BENCH_` prefix. A local `backend/.env` file, copied from `backend/.env.example`, supplies:

| Variable | Purpose |
| --- | --- |
| `BENCH_AUTH_USERNAME` | Username for the local dashboard login. |
| `BENCH_AUTH_PASSWORD` | Password for that user. |
| `BENCH_AUTH_SECRET` | Secret used to sign the session cookie. |

When credentials are configured, the dashboard requires a login and the API accepts requests only with a valid session. Sessions use an HTTP cookie signed with `BENCH_AUTH_SECRET`. Keep the secret stable across restarts so active sessions remain valid, and never commit the `.env` file. See [SECURITY.md](../SECURITY.md) for credential handling.

This project is intended for a single local user. It binds to `127.0.0.1` and is not designed to be exposed to a public network.

## Live progress and run recovery

`GET /api/benchmarks/runs/{run_id}/stream` returns Server-Sent Events with `text/event-stream`. Each event has this envelope:

```json
{
  "event": "task_completed",
  "run_id": "uuid",
  "timestamp": "ISO-8601 timestamp",
  "data": { "task_id": "coding_bug_fix", "score": 82.0, "passed": true }
}
```

Emitted event types include `model_loading`, `model_loaded`, `task_started`, `task_completed`, `model_error`, `model_unloading`, `model_unloaded`, `run_completed`, `run_failed`, and `run_cancelled`. The response sets `Cache-Control: no-cache` and `X-Accel-Buffering: no` so proxies do not buffer progress.

The runner keeps an in-memory history of events per run and a set of subscriber queues. `subscribe()` replays the buffered history before streaming new events, then ends when it sees a terminal event. That is what makes an active run recover after a tab is closed or refreshed: reopening the run page reconnects to the same `run_id`, replays progress already emitted, and continues from the live queue. Run metadata and final results remain in SQLite through `GET /api/benchmarks/runs` and `GET /api/benchmarks/runs/{run_id}`. The in-memory event buffer lasts for the lifetime of the backend process, so a backend restart ends live streaming; the persisted run row and completed results are still available.

`POST /api/benchmarks/runs/{run_id}/cancel` requests cooperative cancellation. A cancelled run finishes the current step, performs cleanup, and ends with `run_cancelled`.

## Hardware-Fit Model Finder

The finder lives under `/api/finder/*` and is exposed in the dashboard as the Hardware-Fit Model Finder. It combines the live hardware snapshot with discovered model metadata to answer a practical question: which locally available models fit this machine's RAM and VRAM, and how much headroom is left?

Inputs come from real sources only:

- `GET /api/hardware/current` for RAM, VRAM, and GPU availability.
- `GET /api/models` for provider status, model IDs, model type, and load state.
- Model size information reported by the live providers and their CLIs.

The finder returns per-model fit assessments with the constraints used, so a user can filter or sort models before starting a benchmark. A machine without `nvidia-smi` still gets RAM-based guidance; GPU-specific fields are reported as unavailable rather than assumed. The finder never guesses a model list and never starts a run by itself.

## Storage and exports

SQLite at `backend/data/benchmarks.db` stores run metadata (including `selected_tasks_json`), task results, score breakdowns, tool traces, raw outputs, and telemetry samples. The database is created on first start; an existing database gains the `selected_tasks_json` column through a startup migration.

- `GET /api/benchmarks/leaderboard` uses the newest result per model and task to build category winners and "When to Use Each Model" profiles.
- `GET /api/benchmarks/runs/{run_id}/export.csv` exports one run as UTF-8 CSV.
- `GET /api/benchmarks/leaderboard/export.csv` exports the global comparison as UTF-8 CSV.

## Configuration reference

| Variable | Default | Purpose |
| --- | --- | --- |
| `BENCH_OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama HTTP endpoint |
| `BENCH_LMSTUDIO_BASE_URL` | `http://localhost:1234` | LM Studio HTTP endpoint |
| `BENCH_LMS_CLI_PATH` | auto-detected | Path to the `lms` CLI |
| `BENCH_OLLAMA_CLI_PATH` | auto-detected | Path to the `ollama` CLI |
| `BENCH_DB_PATH` | `backend/data/benchmarks.db` | SQLite storage location |
| `BENCH_CORS_ORIGINS` | localhost and 127.0.0.1 on port 3000 | Allowed browser origins |
| `BENCH_AUTH_USERNAME` | unset | Local login username |
| `BENCH_AUTH_PASSWORD` | unset | Local login password |
| `BENCH_AUTH_SECRET` | unset | Session cookie signing secret |

## Related documents

- [README.md](../README.md) for installation and quick start.
- [BENCHMARKS.md](BENCHMARKS.md) for suites, tasks, and scoring.
- [CONTRIBUTING.md](../CONTRIBUTING.md) for the development workflow and gates.
- [SECURITY.md](../SECURITY.md) for credential handling and reporting.
