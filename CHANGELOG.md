# Changelog

All notable changes to **AI Local Bench** are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-12

### Added
- **6th Benchmark Suite (`scene_3d_blender`) — 3D WebGL (Three.js + GSAP) & Automatic Blender MCP** ([#36](https://github.com/RamezHany/ai-local-bench/pull/36)):
  - `threejs_gsap_card` (`scene_3d_web`, small): interactive Three.js + GSAP showcase card with camera rig, lighting, render loop, resize handling, and resource teardown.
  - `threejs_gsap_stage` (`scene_3d_web`, medium): multi-object grouped Three.js + GSAP product stage with `OrbitControls`/camera controls, `Raycaster` pointer picking, sequenced `gsap.timeline` transitions, and cleanup.
  - `blender_mcp_scene` (`blender_mcp`, medium): zero-install in-memory `BlenderMcpEnv` sandbox implementing six deterministic tools (`blender_get_scene_info`, `blender_create_object`, `blender_set_material`, `blender_set_camera_and_light`, `blender_animate_keyframe`, `blender_render_preview`) with live scene-mutation verification — no external Blender install or manual MCP server setup needed.
  - Added `best_3d_blender` winner card and tag plus `scene_3d_web` / `blender_mcp` categories across the advisor, CSV exporter, dashboard constants, documentation, and landing page (`tab-3d` / `panel-3d`).
- **Granular Model, Suite, and Individual Task Selection** ([#36](https://github.com/RamezHany/ai-local-bench/pull/36)):
  - Added optional `task_ids` filtering in `BenchmarkRunCreate`, `select_tasks`, `BenchmarkRunner.start_run`, and `/api/benchmarks/runs`, backed by `selected_tasks_json` persistence and an additive `ALTER TABLE` migration in SQLite.
  - Added per-task checkboxes, suite checkboxes with indeterminate partial state, **Select All Models** / **Select All Tests** / **Clear Tests** controls in `ModelsTab`, and task-level progress totals in `LiveMonitorTab`.
- **Environment Configuration Templates** ([#38](https://github.com/RamezHany/ai-local-bench/pull/38)):
  - Added root `.env.example` and expanded `backend/.env.example` to document `BENCH_AUTH_*`, `BENCH_OLLAMA_*`, `BENCH_LMSTUDIO_*`, `BENCH_LMS_CLI_PATH`, `BENCH_DB_PATH`, `BENCH_CORS_ORIGINS`, and frontend `NEXT_PUBLIC_API_BASE`.
- **Project Identity, Logo, and Icons** ([#31](https://github.com/RamezHany/ai-local-bench/pull/31), [#33](https://github.com/RamezHany/ai-local-bench/pull/33), [#35](https://github.com/RamezHany/ai-local-bench/pull/35), [#39](https://github.com/RamezHany/ai-local-bench/pull/39), [#40](https://github.com/RamezHany/ai-local-bench/pull/40)):
  - Rebranded repository, API metadata, dashboard UI, docs, and landing page to **AI Local Bench** (`ai-local-bench`), with updated logo (`assets/logo.png`), square-corner app/favicon icons, Star badge, and updated Sponsor link.

### Changed
- **Generic System 1 Decision Model Support** ([#27](https://github.com/RamezHany/ai-local-bench/pull/27), [#28](https://github.com/RamezHany/ai-local-bench/pull/28)):
  - Generalized System 1 support beyond `tev1` to any System 1 decision model served by Ollama `/v1/systemone` (and any System 2 chat model via structured JSON fallback).
  - Added `_is_chat_unsupported_error` fallback in `InferenceClient.system_one` so Ollama models returning HTTP 400 on `/api/chat` when `/api/show` omits `"decision"` automatically route through `/v1/systemone`.
  - Updated `README.md`, `docs/USAGE_GUIDE.md`, `docs/BENCHMARKS.md`, and `landing/index.html` with `6 Suites / 14 Tasks` and generic System 1 coverage.

## [1.0.0] - 2026-12-12

### Added
- Initial **AI Local Bench** sequential benchmarking platform for live Ollama (`http://localhost:11434`) and LM Studio (`http://localhost:1234` + `lms` CLI) models with strict single-model memory unloading ([#2](https://github.com/RamezHany/ai-local-bench/pull/2)).
- Fixed deterministic benchmark suites covering Website Management/SEO & Google Analytics MCP (`site_analytics`), Coding/UI/Planning, Ideation, Multi-Tool Orchestration (`multi_tool`), and System 1 Decisions (`noul`, `choice`, `score`) ([#2](https://github.com/RamezHany/ai-local-bench/pull/2), [#15](https://github.com/RamezHany/ai-local-bench/pull/15), [#17](https://github.com/RamezHany/ai-local-bench/pull/17), [#22](https://github.com/RamezHany/ai-local-bench/pull/22)).
- Live CPU, RAM, and NVIDIA GPU (`psutil` + `nvidia-smi`) telemetry, SSE streaming, `"When to Use Each Model"` advisor, UTF-8 CSV exports, `.env` login protection, closed-tab active run recovery (`run_events`), and `/api/finder/*` Hardware-Fit Model Recommender & GGUF Finder ([#2](https://github.com/RamezHany/ai-local-bench/pull/2), [#8](https://github.com/RamezHany/ai-local-bench/pull/8), [#9](https://github.com/RamezHany/ai-local-bench/pull/9), [#10](https://github.com/RamezHany/ai-local-bench/pull/10)).
- Open-source documentation (`README.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `docs/*`) and static GitHub Pages landing site (`landing/`) with deployment workflow ([#7](https://github.com/RamezHany/ai-local-bench/pull/7), [#16](https://github.com/RamezHany/ai-local-bench/pull/16), [#18](https://github.com/RamezHany/ai-local-bench/pull/18)).

[1.1.0]: https://github.com/RamezHany/ai-local-bench/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/RamezHany/ai-local-bench/releases/tag/v1.0.0
