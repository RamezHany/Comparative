# Repository Guidelines — Local LLM Benchmark & Comparison Tool

## Project Overview
A full-stack local LLM benchmarking and comparison dashboard for **Ollama** and **LM Studio**.
Everything in this repository (code, UI labels, prompts, reports, comments, tests) MUST be in **English**.

## Architecture
- `backend/`: Python 3.12 + FastAPI + SQLite (`aiosqlite` / `sqlite3`) + `psutil` + `httpx`.
- `frontend/`: Next.js 16+ (App Router, TypeScript, Tailwind CSS).

## Critical Engineering Rules
1. **Strict Sequential Model Execution**: Never run two models concurrently. Always unload all models from Ollama and LM Studio RAM/VRAM before loading the next model, and verify memory is freed.
2. **Real Discovery & Telemetry**: Query live Ollama (`http://localhost:11434`) and LM Studio (`http://localhost:1234` + `lms` CLI) endpoints and real host CPU/RAM/GPU (`psutil` + `nvidia-smi`) metrics. Never hardcode fake model lists or fake telemetry.
3. **Code Quality**: Keep modules small, clean, and well-typed. No dead code, no duplicated logic, no placeholder stubs on required paths.
4. **Gates**:
   - Backend: `python -m pytest backend/tests -q`
   - Frontend: `npm --prefix frontend run lint` and `npm --prefix frontend run build`
5. **Git**: Never run `git add` or `git commit` inside delegated runs; leave changes uncommitted in the working tree for orchestrator review.
