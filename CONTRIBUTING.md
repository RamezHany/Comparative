# Contributing

Thanks for helping improve AI Local Bench (the Local LLM & System 1 Benchmark & Comparison Tool). This project runs entirely on your own hardware against local Ollama and LM Studio servers, so contributions must keep discovery, telemetry, and results grounded in real data.

Everything in this repository is in English, including code, UI labels, prompts, reports, comments, tests, and documentation.

## Getting set up

### Prerequisites

- Python 3.12 or newer, with `pip`.
- Node.js 20.19 or newer (22 LTS recommended), with `npm`.
- Ollama running at `http://localhost:11434` with at least one LLM pulled.
- LM Studio running at `http://localhost:1234` with the `lms` CLI available. The CLI is detected on `PATH`, then at `%USERPROFILE%\.lmstudio\bin\lms.exe`.
- Optional: an NVIDIA GPU with `nvidia-smi` on `PATH` for GPU telemetry. GPU fields report as unavailable when it is missing.

### Backend

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements-dev.txt
```

The backend is a FastAPI application. Start it on loopback only:

```powershell
cd backend
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Interactive API documentation is at `http://127.0.0.1:8000/docs`.

### Frontend

```powershell
npm --prefix frontend install
npm --prefix frontend run dev -- --hostname 127.0.0.1 --port 3000
```

The frontend uses Next.js 16+ with the App Router, TypeScript, and Tailwind CSS. It listens on `http://127.0.0.1:3000`.

### Authentication settings

Copy `backend/.env.example` to `backend/.env` and set your own values:

| Variable | Purpose |
| --- | --- |
| `BENCH_AUTH_USERNAME` | Login username for local dashboard access. |
| `BENCH_AUTH_PASSWORD` | Login password for that user. |
| `BENCH_AUTH_SECRET` | Secret used to sign the session cookie. |

The `.env` file is local configuration. Never commit it or paste its values into an issue, pull request, or log. See [SECURITY.md](SECURITY.md) for credential handling and vulnerability reporting.

### One-command launch

From the repository root on Windows:

```powershell
.\start.ps1
```

On Linux or macOS:

```sh
./start.sh
```

Both start the servers on `127.0.0.1` and stop them together. Use `.\start.ps1 -Prod` or `./start.sh --prod` to build the frontend first and serve the production bundle.

## Coding standards

- Keep modules small, focused, and well typed. Prefer explicit functions over hidden side effects.
- Remove dead code and duplicated logic. Do not leave placeholder stubs on required paths.
- Backend settings live in `backend/app/config.py` with the `BENCH_` prefix. Query live providers in `backend/app/services/`, and keep benchmark tasks, scoring, and reporting in `backend/app/benchmarks/`.
- Prompts and evaluation criteria in `backend/app/benchmarks/suites.py` and `backend/app/benchmarks/evaluator.py` define the comparison baseline. Changing them changes every model's score, so call that out in your pull request.
- Add tests for new behavior under `backend/tests/`. Mock provider and GPU calls so tests do not require live hardware.
- UI work must keep text in English and follow the existing component patterns in `frontend/src/components/`.
- Do not add hardcoded model lists, fake telemetry, or fabricated results.

## Strict sequential execution

Only one model may occupy inference memory at a time. This is a hard rule, not an optimization:

1. Unload every model from both Ollama and LM Studio (`unload_all`).
2. Confirm the lifecycle state is clean.
3. Load exactly one model.
4. Sample hardware and run all selected tasks for that model.
5. Unload all models again and verify memory is free before loading the next model.

Do not introduce code that loads two models concurrently, skips the unload step, or ignores a failed unload. Cancellation must stop after the current step so the unload still happens. Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full lifecycle.

## Pull request workflow

1. Find or open an issue describing the work, and reference it in your commits.
2. Create a branch from the default branch, for example `feat/issue-12-finder-filter`.
3. Make atomic commits with clear messages, for example `feat: add VRAM filter to finder (#12)`.
4. Open a pull request using [the PR template](.github/PULL_REQUEST_TEMPLATE.md) and link the issue.
5. Complete the review, address feedback, and let a maintainer merge. Do not push directly to `main` or `master`.
6. Keep changes uncommitted only when a maintainer explicitly asks for a local review first.

## Gates

Run all three from the repository root before requesting review:

```powershell
python -m pytest backend/tests -q
npm --prefix frontend run lint
npm --prefix frontend run build
```

A pull request is not ready if any gate fails. If a change is documentation-only, run the gates anyway to confirm nothing regressed.

## Reporting problems

Use [the bug report template](.github/ISSUE_TEMPLATE/bug_report.md) and include your OS, GPU and VRAM, Ollama version, and LM Studio version. Report security issues privately as described in [SECURITY.md](SECURITY.md). By participating you agree to [the Code of Conduct](CODE_OF_CONDUCT.md).
