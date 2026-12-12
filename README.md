# Local LLM Benchmark & Comparison Tool

## Overview

A full-stack dashboard for benchmarking and comparing local language models served by **Ollama** and **LM Studio** on your own hardware. Models are discovered from the live provider endpoints, run one at a time under strict memory management, and scored on a fixed set of tasks. Results feed a leaderboard, a "When to Use Each Model" advisor, and CSV exports.

- Backend: Python 3.12 + FastAPI + SQLite, listening on `127.0.0.1:8000`.
- Frontend: Next.js (App Router, TypeScript, Tailwind CSS), listening on `127.0.0.1:3000`.

Everything runs locally. No model list, telemetry value, or benchmark result is hardcoded.

## Key Features

- **Live model discovery.** Queries Ollama at `http://localhost:11434` and LM Studio at `http://localhost:1234` (plus the `lms` CLI). Embedding models are hidden unless requested. Provider reachability is reported alongside the models.
- **Strict sequential execution and memory management.** Only one model runs at a time. Before a model loads, all loaded models are unloaded from both providers; after each model, unload is verified to be clean before the next model starts.
- **Four fixed benchmark suites / eight tasks**, identical for every model:
  - **Website Management, SEO & Google Analytics MCP** (`seo_analytics_mcp`) — SEO audit and meta-tag optimization, Google Analytics conversion regression monitoring, SEO article with FAQPage schema.
  - **Coding, UI & Technical Planning** (`coding_engineering`) — fix a sliding-window rate limiter, accessible comparison card component, scheduled benchmarks and webhook alerts design.
  - **Ideation & Product Strategy** (`ideation`) — five growth experiments.
  - **Multi-Tool Calling & Orchestration** (`multi_tool_orchestration`) — resolve an enterprise churn alert using ten chained tools with error recovery.
    - Tool-based tasks run against deterministic in-memory MCP sandboxes for SEO, Google Analytics, and enterprise tools.
  - Runs use `full` mode (all discovered LLM models) or `custom` mode (selected model IDs and suite IDs).
- **Real hardware telemetry.** Live CPU, RAM, and NVIDIA GPU metrics via `psutil` and `nvidia-smi`, sampled during runs and summarized as peak VRAM/RAM and average CPU/GPU utilization.
- **"When to Use Each Model" advisor.** Aggregates the newest result per model and task into category winners, per-model strengths and weaknesses, and plain-English usage recommendations.
- **CSV export.** Download a single run's task results or the global leaderboard comparison as UTF-8 CSV.
- **Live progress.** Benchmark runs stream status over Server-Sent Events and support cooperative cancellation.

## Prerequisites

- **Python 3.12+** (backend) with pip.
- **Node.js 18+** and npm (frontend).
- **Ollama** running locally at `http://localhost:11434` with at least one LLM pulled.
- **LM Studio** running locally at `http://localhost:1234` with the `lms` CLI available. The CLI is auto-detected on `PATH`, falling back to `%USERPROFILE%\.lmstudio\bin\lms.exe`.
- **Optional:** an NVIDIA GPU with `nvidia-smi` on `PATH` for GPU telemetry. Without it, GPU fields report as unavailable.

## Quick Start

### One-command launch (Windows PowerShell)

From the repository root:

```powershell
.\start.ps1
```

This starts the backend on `http://127.0.0.1:8000` and the Next.js development server on `http://127.0.0.1:3000`. Both child processes stop together when either exits or when you press **Ctrl+C** in the terminal.

To serve a production build instead of the development server:

```powershell
.\start.ps1 -Prod
```

`-Prod` builds the frontend first, then starts it with `next start`. Open `http://127.0.0.1:3000` after both servers report ready.

### Manual launch

Use two terminals from the repository root.

Backend:

```powershell
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend (development):

```powershell
npm --prefix frontend run dev -- --hostname 127.0.0.1 --port 3000
```

Frontend (production, build once then serve):

```powershell
npm --prefix frontend run build
npm --prefix frontend run start -- --hostname 127.0.0.1 --port 3000
```

### Configuration

Backend settings are read from the environment with a `BENCH_` prefix:

| Variable | Default | Purpose |
| --- | --- | --- |
| `BENCH_OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama HTTP endpoint |
| `BENCH_LMSTUDIO_BASE_URL` | `http://localhost:1234` | LM Studio HTTP endpoint |
| `BENCH_LMS_CLI_PATH` | auto-detected | Path to the `lms` CLI |
| `BENCH_OLLAMA_CLI_PATH` | auto-detected | Path to the `ollama` CLI |
| `BENCH_DB_PATH` | `backend/data/benchmarks.db` | SQLite storage location |
| `BENCH_CORS_ORIGINS` | `http://localhost:3000`, `http://127.0.0.1:3000` | Allowed browser origins |

## Key API Endpoints

Base URL: `http://127.0.0.1:8000`. Interactive OpenAPI docs are at `/docs`.

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Backend liveness check |
| `GET` | `/api/hardware/current` | Live CPU/RAM/GPU snapshot |
| `GET` | `/api/models` | Discovered models, provider status, and load state (`refresh`, `include_embeddings` query parameters) |
| `GET` | `/api/lifecycle/status` | Models currently loaded in each provider |
| `POST` | `/api/models/load` | Unload everything, then load one model (`{"provider": "ollama", "model_key": "..."}`) |
| `POST` | `/api/models/unload` | Unload one model |
| `POST` | `/api/models/unload-all` | Release all loaded models |
| `GET` | `/api/benchmarks/suites` | Fixed suites and the eight tasks |
| `POST` | `/api/benchmarks/runs` | Start a run (`mode`: `full` or `custom`, plus `model_ids` / `suite_ids`) |
| `GET` | `/api/benchmarks/runs` | Recent runs (`limit` query parameter) |
| `GET` | `/api/benchmarks/runs/{run_id}` | Run details with task results and report |
| `GET` | `/api/benchmarks/runs/{run_id}/stream` | Live progress as Server-Sent Events |
| `POST` | `/api/benchmarks/runs/{run_id}/cancel` | Request cooperative cancellation |
| `GET` | `/api/benchmarks/runs/{run_id}/export.csv` | Export one run as CSV |
| `GET` | `/api/benchmarks/leaderboard` | Winners and "When to Use Each Model" profiles |
| `GET` | `/api/benchmarks/leaderboard/export.csv` | Export the leaderboard as CSV |

A quick verification request once the backend is running:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

## Verification

Run these from the repository root:

```powershell
python -m pytest backend/tests -q
npm --prefix frontend run lint
npm --prefix frontend run build
```

## Project Layout

- `backend/app/api/routes.py` — HTTP endpoints.
- `backend/app/services/` — live discovery, model lifecycle, hardware telemetry, and inference.
- `backend/app/benchmarks/` — fixed suites, in-memory MCP tool sandboxes, runner, evaluator, advisor, and CSV exporter.
- `backend/data/benchmarks.db` — SQLite results database (created on first run).
- `frontend/` — Next.js dashboard.
- `start.ps1` — Windows launcher for both servers.
