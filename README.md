<p align="center"><img src="assets/logo.png" alt="AI Local Bench — Sequential Local LLM & System 1 Benchmark Dashboard for Ollama & LM Studio" width="100%" /></p>

# AI Local Bench

Benchmark and compare local language models on your own hardware. This dashboard discovers models from live Ollama and LM Studio endpoints, runs them one at a time under strict memory management, scores them on fourteen fixed tasks, and turns the results into a leaderboard, a "When to Use Each Model" advisor, and CSV exports.

Everything runs locally. No model list, telemetry value, or benchmark result is hardcoded.

Live GitHub Pages landing page: [ramezhany.github.io/ai-local-bench](https://ramezhany.github.io/ai-local-bench/).

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-blue.svg)
![Next.js 16+](https://img.shields.io/badge/Next.js-16%2B-black.svg)
![FastAPI](https://img.shields.io/badge/API-FastAPI-009485.svg)
![Ollama & LM Studio](https://img.shields.io/badge/Providers-Ollama%20%26%20LM%20Studio-lightgrey.svg)
[![Sponsor this project](https://img.shields.io/badge/Sponsor-GitHub%20Sponsors-ea4aaa.svg)](https://github.com/sponsors/RamezHany)
<a href="https://github.com/RamezHany/ai-local-bench"><img src="https://img.shields.io/badge/Star-on%20GitHub-181717?style=for-the-badge&logo=github&logoColor=white" alt="Star on GitHub"/></a>

## Key Features

- **Live Discovery.** Queries Ollama at `http://localhost:11434` and LM Studio at `http://localhost:1234` plus the `lms` CLI. Embedding models are hidden unless requested, and provider reachability is reported next to the model list.
- **Strict Sequential Memory Management.** Only one model runs at a time. Every model is unloaded from both providers before the next one loads, and the clean state is verified after each unload.
- **Hardware-Fit Model Finder.** Compares live CPU, RAM, and GPU data with discovered model metadata through the `/api/finder/*` endpoints, so you can see which local models fit your machine before starting a run.
- **Persistent Background Runs across tab closures.** Progress streams over Server-Sent Events. The runner buffers each run's events, so closing or refreshing a tab and reopening the run replays progress and resumes the live stream.
- **`.env` Username/Password Protection.** Set `BENCH_AUTH_USERNAME`, `BENCH_AUTH_PASSWORD`, and `BENCH_AUTH_SECRET` to require a local login with a signed session.
- **6 Fixed Suites / 14 Tasks.** The same prompts, fixtures, and tool sandboxes for every model, covering SEO and Google Analytics MCP, coding and technical planning, ideation, multi-tool orchestration, System 1 decisions, Three.js + GSAP 3D scenes, and an automatic zero-install Blender MCP sandbox. Select all models and tests, or pick specific models, suites, and individual tasks.
- **System 1 and System 2 Coverage.** Alongside System 2 generative models evaluated through the provider chat APIs, the tool runs System 1 decision suites against any Ollama model served at `/v1/systemone` (`togethercomputer/tev1`, pulled with `ollama pull tev1`, is just one example), with a structured JSON fallback for System 2 chat models. See the [Usage Guide](docs/USAGE_GUIDE.md) for provider setup.
- **Hardware Telemetry.** Live CPU, RAM, and NVIDIA GPU metrics from `psutil` and `nvidia-smi`, sampled during each task and summarized as peak VRAM and RAM with average CPU and GPU utilization.
- **"When to Use Each Model" Advisor.** Aggregates the newest result per model and task into category winners, per-model strengths and weaknesses, and plain-English recommendations.
- **CSV Export.** Download one run's task results or the global leaderboard comparison as UTF-8 CSV.

## Prerequisites

- Python 3.12+ with `pip`.
- Node.js 18+ and npm.
- Ollama at `http://localhost:11434` with at least one LLM pulled.
- LM Studio at `http://localhost:1234` with the `lms` CLI available. The CLI is auto-detected on `PATH`, falling back to `%USERPROFILE%\.lmstudio\bin\lms.exe`.
- Optional: an NVIDIA GPU with `nvidia-smi` on `PATH` for GPU telemetry. Without it, GPU fields report as unavailable.

## Quick Start

### One-command launch (Windows PowerShell)

From the repository root:

```powershell
.\start.ps1
```

This starts the backend at `http://127.0.0.1:8000` and the Next.js development server at `http://127.0.0.1:3000`. Both child processes stop together when either exits or when you press Ctrl+C.

To build the frontend and serve the production bundle instead:

```powershell
.\start.ps1 -Prod
```

### Manual launch

Use two terminals from the repository root.

Backend:

```powershell
cd backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Frontend (development):

```powershell
npm --prefix frontend install
npm --prefix frontend run dev -- --hostname 127.0.0.1 --port 3000
```

Frontend (production, build once then serve):

```powershell
npm --prefix frontend run build
npm --prefix frontend run start -- --hostname 127.0.0.1 --port 3000
```

### Local login configuration

Copy the example file and set your own credentials:

```powershell
Copy-Item backend\.env.example backend\.env
```

| Variable | Purpose |
| --- | --- |
| `BENCH_AUTH_USERNAME` | Username for the local dashboard login. |
| `BENCH_AUTH_PASSWORD` | Password for that user. |
| `BENCH_AUTH_SECRET` | Secret used to sign the session cookie. |

The `.env` file stays on your machine. Never commit it or share its values. Details are in [SECURITY.md](SECURITY.md).

### Other settings

Backend settings use the `BENCH_` prefix and can also be supplied as environment variables.

| Variable | Default | Purpose |
| --- | --- | --- |
| `BENCH_OLLAMA_BASE_URL` | `http://localhost:11434` | Ollama HTTP endpoint |
| `BENCH_LMSTUDIO_BASE_URL` | `http://localhost:1234` | LM Studio HTTP endpoint |
| `BENCH_LMS_CLI_PATH` | auto-detected | Path to the `lms` CLI |
| `BENCH_OLLAMA_CLI_PATH` | auto-detected | Path to the `ollama` CLI |
| `BENCH_DB_PATH` | `backend/data/benchmarks.db` | SQLite storage location |
| `BENCH_CORS_ORIGINS` | `http://localhost:3000`, `http://127.0.0.1:3000` | Allowed browser origins |

## API Overview

Base URL: `http://127.0.0.1:8000`. Interactive OpenAPI documentation is at `/docs`.

| Method | Endpoint | Description |
| --- | --- | --- |
| `GET` | `/api/health` | Backend liveness check |
| `GET` | `/api/hardware/current` | Live CPU, RAM, and GPU snapshot |
| `GET` | `/api/models` | Discovered models, provider status, and load state (`refresh`, `include_embeddings`) |
| `GET` | `/api/lifecycle/status` | Models currently loaded in each provider |
| `POST` | `/api/models/load` | Unload everything, then load one model |
| `POST` | `/api/models/unload` | Unload one model |
| `POST` | `/api/models/unload-all` | Release all loaded models |
| `GET` | `/api/finder/*` | Hardware-fit assessments for discovered models |
| `GET` | `/api/benchmarks/suites` | Six fixed suites and fourteen tasks |
| `POST` | `/api/benchmarks/runs` | Start a run (`mode`: `full` or `custom`, plus `model_ids`, `suite_ids` / `task_ids`) |
| `GET` | `/api/benchmarks/runs` | Recent runs (`limit`) |
| `GET` | `/api/benchmarks/runs/{run_id}` | Run details with task results and report |
| `GET` | `/api/benchmarks/runs/{run_id}/stream` | Live progress as Server-Sent Events |
| `POST` | `/api/benchmarks/runs/{run_id}/cancel` | Request cooperative cancellation |
| `GET` | `/api/benchmarks/runs/{run_id}/export.csv` | Export one run as CSV |
| `GET` | `/api/benchmarks/leaderboard` | Winners and "When to Use Each Model" profiles |
| `GET` | `/api/benchmarks/leaderboard/export.csv` | Export the leaderboard as CSV |

When local authentication is configured, sign in through the dashboard first. Browser requests then carry a signed session cookie.

Quick check once the backend is running:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/api/health
```

## Documentation

- [Code Reference](docs/CODE_REFERENCE.md): backend and frontend module maps, public classes, endpoints, settings, SQLite tables, and step-by-step developer guides.
- [Usage Guide](docs/USAGE_GUIDE.md): provider setup, local login, launching the app, the Hardware-Fit Model Finder, benchmark runs and reconnection, the advisor, tool traces, and CSV exports.
- [Architecture](docs/ARCHITECTURE.md): components, memory lifecycle, telemetry, sessions, run recovery, and the finder.
- [Benchmarks](docs/BENCHMARKS.md): the six suites, fourteen tasks, and deterministic 0 to 100 scoring.
- [Changelog](CHANGELOG.md): release history and summary of changes across versions.
- [Contributing](CONTRIBUTING.md): setup, coding standards, pull request workflow, and gates.
- [Security](SECURITY.md): credential handling and private vulnerability reporting.
- [Code of Conduct](CODE_OF_CONDUCT.md): community standards based on Contributor Covenant 2.1.

## Project Naming & GitHub Topics

The repository is named **AI Local Bench** (`ai-local-bench`) to reflect its purpose: benchmarking local models and System 1 decision models on a single machine. GitHub topics: `local-llm`, `ollama`, `lm-studio`, `llm-benchmark`, `llm-evaluation`, `system-1`, `decision-models`, `system-2`, `mcp`, `gpu-telemetry`, `fastapi`, `nextjs`, `gguf`, `ai-tools`, `open-source`.

## Verification

Run these from the repository root:

```powershell
python -m pytest backend/tests -q
npm --prefix frontend run lint
npm --prefix frontend run build
```

## GitHub Pages Deployment

The landing page at <https://ramezhany.github.io/ai-local-bench/> is published by `.github/workflows/pages.yml`. In repository **Settings → Pages → Build and deployment**, set **Source** to **GitHub Actions**; otherwise the deploy job fails with a "Get Pages site failed" error. The workflow resolves the target branch from `github.event.repository.default_branch`, so renaming the default branch does not stop deployments. All other branches are skipped.

The same workflow triggers on `workflow_dispatch` for manual redeploys. Workflow actions are pinned to full commit SHAs and kept current by `.github/dependabot.yml`. CI runs tests, lint, typecheck, and build on every push and pull request via `.github/workflows/ci.yml`.

### Repository social preview

`assets/social-preview.png` is a ready-to-upload 1280×640 branded image matching the landing page. A repository administrator must set it in **Settings → General → Social preview → Upload image**; this is a repository setting and cannot be applied from a pull request.

## Project Layout

- `backend/app/api/routes.py`: HTTP endpoints.
- `backend/app/services/`: live discovery, model lifecycle, hardware telemetry, and inference.
- `backend/app/benchmarks/`: fixed suites, in-memory MCP tool sandboxes, runner, evaluator, advisor, and CSV exporter.
- `backend/data/benchmarks.db`: SQLite results database, created on first run.
- `frontend/`: Next.js dashboard.
- `start.ps1`: Windows launcher for both servers.
- `docs/`: architecture, benchmarks, code reference, and usage guide documentation.

## Sponsorship & Support

If this project saves you time, you can support the maintainer through [GitHub Sponsors](https://github.com/sponsors/RamezHany). Active and optional sponsorship platforms are listed in [.github/FUNDING.yml](.github/FUNDING.yml). Maintainers and contributors can uncomment and fill in their own handles there.

The maintainer is [Ramez Hany](https://ramez-hany.com) — [GitHub](https://github.com/RamezHany) and [LinkedIn](https://www.linkedin.com/in/rramezhany/).

For bugs and ideas, open an issue with [the bug report](.github/ISSUE_TEMPLATE/bug_report.md) or [feature request](.github/ISSUE_TEMPLATE/feature_request.md) template. Pull requests should follow [the PR template](.github/PULL_REQUEST_TEMPLATE.md).

## License

Released under the MIT License. See [LICENSE](LICENSE). Copyright (c) 2026 Ramez Hany.
