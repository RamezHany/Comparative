# Usage Guide

This manual is for people who want to run AI Local Bench on their own machine. It explains how to install and start the model providers, configure the optional login, launch the dashboard, check whether models fit in memory, run benchmarks, recover a run after closing the browser tab, read the advisor and tool traces, and export CSV reports.

Everything runs locally. The tool reads live model and hardware data and never uses a hardcoded model list or invented telemetry. For implementation details, see [CODE_REFERENCE.md](CODE_REFERENCE.md); for the task definitions and rubrics, see [BENCHMARKS.md](BENCHMARKS.md). A hosted overview is available at <https://ramezhany.github.io/ai-local-bench/>.

## 1. What you need

- Windows with PowerShell 5.1 or newer (`start.ps1`), or Linux/macOS with a POSIX shell (`./start.sh`).
- Python 3.12+ with `pip`.
- Node.js 20.19+ (22 LTS recommended) with `npm`.
- Ollama listening on `http://localhost:11434` with at least one model pulled.
- LM Studio listening on `http://localhost:1234` with the `lms` CLI available.
- Optional: **Unsloth Studio** listening on `http://localhost:8888` (can be used both as a model provider and as the unified execution runtime for Ollama/LM Studio models).
- Optional: an NVIDIA GPU with `nvidia-smi` on `PATH` for GPU telemetry. Without it, GPU fields simply show as unavailable.

The dashboard is served at `http://127.0.0.1:3000` and the API at `http://127.0.0.1:8000`. Both bind to loopback only.

## 2. Install and start the model providers

### Ollama

1. Install Ollama from the official installer and confirm it is on `PATH`:

   ```powershell
   ollama --version
   ```

2. Start the Ollama server if it is not already running (the desktop app starts it automatically):

   ```powershell
   ollama serve
   ```

3. Pull at least one generative model. For example:

   ```powershell
   ollama pull llama3.2
   ollama list
   ```

4. To work with System 1 Decision Models, pull or import any decision model that Ollama serves through `/v1/systemone`. For example:

   ```powershell
   ollama pull tev1
   ollama list
   ```

   `tev1` (`togethercomputer/tev1`) is one example; any System 1 decision model exposed by Ollama at `/v1/systemone` works the same way. The System 1 suite runs for both System 2 chat models from Ollama and LM Studio (through `/api/chat` and `/v1/chat/completions` with structured JSON output) and for any Ollama `/v1/systemone` decision model. If a model's `/api/show` data does not advertise the `decision` capability, the tool detects Ollama's chat-400 rejection and automatically retries through `/v1/systemone`. Discovery reads installed models from Ollama's `/api/tags`, `/api/ps`, and `/api/show`, so a pulled model appears in the dashboard after a refresh.

### LM Studio and the `lms` CLI

1. Install LM Studio and enable its CLI so that `lms` is on `PATH`. The backend auto-detects the CLI; if it is not on `PATH`, it falls back to `%USERPROFILE%\.lmstudio\bin\lms.exe` on Windows or `~/.lmstudio/bin/lms` on Linux and macOS (only when that file is executable). You can override the path with `BENCH_LMS_CLI_PATH`.

2. Check the CLI and start the local server:

   ```powershell
   lms --version
   lms server status
   lms server start
   ```

3. List what is installed and what is currently loaded:

   ```powershell
   lms ls
   lms ps
   ```

   The backend calls `lms ls --json` and `lms ps --json` directly; if the CLI is unavailable it falls back to LM Studio's `/api/v0/models` and `/v1/models` endpoints.

4. Download a model either from the LM Studio UI or from the CLI. For example:

   ```powershell
   lms get qwen2.5-coder --gguf -y
   ```

   You can also search, install, and benchmark GGUF models from the dashboard's **Model Finder** tab; see section 5.

### Unsloth Studio (optional provider & execution runtime)

1. Start Unsloth Studio locally so its OpenAI-compatible server listens on `http://localhost:8888` (override with `BENCH_UNSLOTH_BASE_URL` in `backend/.env` if needed).
2. If your Unsloth Studio instance requires an API key, set `BENCH_UNSLOTH_API_KEY` in `backend/.env`.
3. In the **Benchmark & Models** tab, use the **Runtime** selector in the Benchmark Suite footer to choose **Native Provider** (run each model on its own provider) or **Unsloth Studio** (route all selected models, including Ollama and LM Studio models, through Unsloth Studio).

## 3. Configure the optional local login

Login is off by default. To require a username and password, create `backend/.env`. The quickest way is to copy the example:

```powershell
Copy-Item backend\.env.example backend\.env
```

Then edit `backend/.env`:

| Variable | Purpose |
| --- | --- |
| `BENCH_AUTH_USERNAME` | Username for the local dashboard login. |
| `BENCH_AUTH_PASSWORD` | Password for that user. |
| `BENCH_AUTH_SECRET` | Secret used to sign the session cookie; keep it stable across restarts. |

Authentication becomes active as soon as both `BENCH_AUTH_USERNAME` and `BENCH_AUTH_PASSWORD` are non-empty. If either is empty, the dashboard opens without a login screen.

The session is an HTTP-only cookie named `bench_session`, signed with `BENCH_AUTH_SECRET`; mutating requests also send a CSRF token from the companion `bench_csrf` cookie. No session token is stored in the browser or placed in URLs. The `.env` file stays on your machine. Never commit it or share its values. See [SECURITY.md](../SECURITY.md) for credential handling.

Other settings can be placed in the same file, for example `BENCH_OLLAMA_BASE_URL`, `BENCH_LMSTUDIO_BASE_URL`, `BENCH_LMS_CLI_PATH`, `BENCH_OLLAMA_CLI_PATH`, `BENCH_DB_PATH`, and `BENCH_CORS_ORIGINS`. The full list is in [CODE_REFERENCE.md](CODE_REFERENCE.md) and [ARCHITECTURE.md](ARCHITECTURE.md).

## 4. Launch the application

From the repository root on Windows, run:

```powershell
.\start.ps1
```

On Linux or macOS, run:

```sh
./start.sh
```

Both launchers start the FastAPI backend on `http://127.0.0.1:8000` and the Next.js development server on `http://127.0.0.1:3000`. Both child processes stop together when either exits or when you press Ctrl+C. Make the POSIX script executable once with `chmod +x start.sh` if needed.

To build the frontend and serve the production bundle instead:

```powershell
.\start.ps1 -Prod
```

```sh
./start.sh --prod
```

If you prefer containers, run `docker compose up --build -d` from the repository root (`backend/.env` is optional; copy `backend/.env.example` to `backend/.env` first to enable login or configure `BENCH_UNSLOTH_API_KEY`).

If you prefer two terminals, start the backend with:

```powershell
cd backend
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

and the frontend with `npm --prefix frontend install` then `npm --prefix frontend run dev -- --hostname 127.0.0.1 --port 3000`.

Open `http://127.0.0.1:3000`. If login is enabled, enter the credentials from `backend/.env` on the sign-in screen. The header shows whether the backend is online; if it is offline, the page displays the exact `uvicorn` command to start it and a **Retry connection** button.

The dashboard has five tabs: **Benchmark & Models**, **Live Monitor**, **Model Finder**, **Comparison & Advisor**, and **Run History & Inspector**. A hardware strip above them shows live CPU, RAM, NVIDIA GPU, and model residency.

## 5. Check whether models fit with the Hardware-Fit Model Finder

Open the **Model Finder** tab before downloading a large model. It answers one practical question: will this model fit in my VRAM and RAM?

1. **Read your budget.** The "Your Hardware Budget" card shows free/total VRAM, available/total RAM, and a "Recommended Max Model Size" in GB. Click **Refresh Budget** after changing hardware or freeing memory. The budget uses about 85% of free VRAM when a GPU is detected, or 60% of available RAM on a CPU-only machine, so some headroom is kept for context and activations.

2. **Review installed fits.** "Best Installed Models for This Machine" ranks every discovered non-embedding LLM. Each row shows a fit badge, fit score, estimated VRAM and total memory, parameter size, quantization, context, and how the estimate was obtained:
   - `full_gpu` — "Full GPU - fits with headroom".
   - `hybrid_gpu_ram` — "Hybrid GPU + RAM - partial offload".
   - `cpu_tight` — "CPU tight - little headroom"; expect slow, CPU-heavy inference.
   - `wont_fit` — "Won't fit - exceeds available memory" or an unknown memory requirement.
   
   LM Studio models use `lms load --estimate-only` when available (`lms_estimate`); otherwise the tool estimates memory from on-disk size and quantization (`size_heuristic`). These are estimates, not guarantees: check the real download size before committing disk space.

3. **Optionally benchmark the best fits.** Click **Benchmark Top Fits** to start a custom run for the top three models with `full_gpu` or `hybrid_gpu_ram` fits.

4. **Search for GGUF models.** Use the search box (for example `qwen2.5-coder`) and a use-case filter: **All**, **Coding**, **SEO & Writing**, **Tool Calling**, or **Lightweight**. Results come from Hugging Face GGUF models and are scored against the same live budget. Each result shows downloads, likes, a recommended quantization, an estimated size, a tool-calling signal, a copyable `lms get ... --gguf -y` command, and the reason behind the fit verdict.

5. **Install from the dashboard.** Click **Install via LM Studio** on a result. This starts a background `lms get` job; its status and output tail are polled every 2 seconds. When the job finishes, the model list and fit ranking refresh automatically. You can also copy the command and run it in PowerShell yourself.

The finder never starts a run by itself and never guesses a model list.

## 6. Run a benchmark

Open **Benchmark & Models**. The **Providers & Discovery** card shows whether Ollama, LM Studio, and Unsloth Studio are reachable and how many models were found. Use **Refresh Models** after installing a new model; tick **Include embeddings** if you also want to see embedding models (they are not benchmarked).

You can optionally enter a **Session name** (automatically stamped with your local date and time) and choose the **Runtime** (`Native Provider` or `Unsloth Studio`) before starting a run.

The **Discovered Models** list supports search, provider filtering, and direct **Load** / **Unload** buttons. Loading a model always releases everything else first, so only one model occupies inference memory at a time.

At the bottom, the **Fixed Benchmark Suite** card lists the six suites and fourteen tasks. Every selected model receives identical prompts, fixtures, and tools.

- **Full Benchmark** — `Run All Models & All Tests` uses all discovered generative models and all fixed tasks. Choose this for a complete comparison.
- **Custom Benchmark** — `Run Selected (N models · M tasks)` uses only the models and tests you tick. This is the mode to use for a newly downloaded model: run `lms get ...` or `ollama pull ...`, click **Refresh Models**, tick the new model, then narrow the tests. `Select All Models` and `Clear` control models; `Select All Tests`, `Clear Tests`, each suite checkbox, and each per-task checkbox control tests. A partially selected suite shows an indeterminate checkbox. `Untested Only` selects models that have no leaderboard profile yet.

Suite 6 adds Three.js + GSAP scenes and a Blender MCP task. The `blender_mcp_scene` task runs automatically inside a built-in in-memory sandbox — no external Blender installation, add-on, or download is needed. Your model and test choices are sent to the API as `model_ids`, `suite_ids` (fully selected suites), and `task_ids` (the exact selected tasks).

### Follow the run live

Starting a run switches to **Live Monitor**. The view shows:

- the model currently in memory and the four lifecycle phases: **Unloading previous**, **Loading model**, **Running tasks**, **Releasing memory**;
- a progress meter with completed over total tasks;
- the live event feed (`model_loading`, `model_loaded`, `task_started`, `task_completed`, `model_unloading`, `model_unloaded`, `model_error`, and terminal events);
- streaming task cards with score, pass/below-threshold status, and any error.

**Cancel Run** is cooperative: the current step finishes, memory is released, and the run ends as `cancelled`. If a second run is requested while one is active, the API returns HTTP 409.

### If you close the browser tab

A run keeps executing on the backend. Reopen the dashboard (or return to **Live Monitor** and select the run from the **Watch run** dropdown): the app calls `/api/benchmarks/runs/active`, replays buffered events, seeds already completed task cards from the stored run detail, and reconnects to the SSE stream. No progress is lost as long as the backend process stays up. Completed runs and results remain in SQLite after a backend restart; only the in-memory live event buffer is lost.

## 7. Read the advisor and inspection tools

### "When to Use Each Model"

Open **Comparison & Advisor**. Choose **Global Leaderboard (Latest per Model)** for the newest result per model and task, or **Historical Run** to restrict the report to one run.

- **Category Winners** shows the awarded models for `best_overall`, `best_seo_analytics_mcp`, `best_coding_bugfix`, `best_ui_planning`, `best_ideation`, `best_multi_tool`, `best_3d_blender`, `best_system1_decisions`, `fastest_model`, and `lightest_footprint`.
- **When to Use Each Model** gives each model a verdict built from its per-category scores, pass rate, speed, and memory footprint, plus explicit **Recommended for** and **Avoid for** lists. A score of 60 or above counts as a pass.
- **Category Score Matrix & Visual Comparison** scales bars across the compared models; latency and memory bars are inverted so longer is always better.

These recommendations are derived from measured results, not written by hand. After changing a prompt or rubric, re-run all models to rebuild the baseline.

### MCP tool traces

Open **Run History & Inspector**, choose a run, and click **Inspect tasks** on a task row. The **Task Detail** drawer shows telemetry (TTFT, duration, load time, throughput, token counts, peak RAM/VRAM, average CPU/GPU), the **Score breakdown criteria**, the verbatim system and user prompts, the full raw model answer, and an **MCP / Multi-Tool call trace**. Each trace entry lists its turn, tool name, JSON arguments, and JSON result. This is the place to see whether the model called the expected tools, recovered from a schema hint, or invented figures. Tasks that do not require tools show no trace.

The same drawer is reachable from a completed run's task results, and **View Report** jumps from a historical run straight to its advisor report.

## 8. Export CSV & Frontier LLM AI Review reports

- In **Comparison & Advisor**, use **Export CSV** in the card header. It exports the global leaderboard when the global scope is selected, or the selected historical run when run scope is active.
- In **Run History & Inspector**, each run row has a **CSV** link for tabular results, plus **AI Review (.md)** and **Copy AI Review** actions to download or copy a forensic Markdown prompt packet (`ai-review-run-<run_id>.md`) containing hardware specs, verbatim prompts, timings, telemetry sample ranges, tool traces, score breakdowns, and raw outputs ready to audit in a frontier LLM.

The CSV exports are UTF-8 files named `benchmark-leaderboard.csv` and `benchmark-run-<run_id>.csv`. They include scores, pass flags, timings, token counts, peak memory, the advisor's `when_to_use` text, and winner tags. The underlying endpoints are `/api/benchmarks/leaderboard/export.csv`, `/api/benchmarks/runs/{run_id}/export.csv`, and `/api/benchmarks/runs/{run_id}/export-ai-review`.

## 9. Troubleshooting

| Symptom | What to check |
| --- | --- |
| "FastAPI service is not reachable" | Start the backend from `backend/` with the `uvicorn` command shown in the banner, then click **Retry connection**. |
| Login rejected | Confirm `BENCH_AUTH_USERNAME` and `BENCH_AUTH_PASSWORD` in `backend/.env` and restart the backend after editing it. |
| No models listed | Confirm `ollama list` and `lms ls` show models; click **Refresh Models**; check the provider status pills for reachability and error details. |
| GPU not detected | Install `nvidia-smi` and ensure it is on `PATH`. CPU and RAM telemetry still work without a GPU. |
| Run stopped when the tab closed | Reopen **Live Monitor** and select the run; progress replays from the stored event log. If the backend was restarted, results are still in **Run History**. |
| Memory not clean | Use **Unload All Models** in the hardware strip; check that no other process is holding a model. The runner normally unloads and verifies memory automatically between models. |

## Related documents

- [README.md](../README.md) — overview, quick start, API overview, and verification commands.
- [ARCHITECTURE.md](ARCHITECTURE.md) — execution lifecycle, telemetry, sessions, and run recovery.
- [BENCHMARKS.md](BENCHMARKS.md) — suites, tasks, and deterministic scoring.
- [CODE_REFERENCE.md](CODE_REFERENCE.md) — symbols, paths, endpoints, settings, and developer guides.
