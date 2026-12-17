"""UTF-8 CSV exports for single runs and the global leaderboard."""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from app.benchmarks.advisor import winner_for
from app.benchmarks.suites import get_task

_SYSTEM_STANDARD_PROMPT = (
    "You are a careful engineer. Follow the task exactly, "
    "answer in English, and preserve all required formatting."
)
_SYSTEM_TOOL_PROMPT = (
    "You are completing a benchmark task in English. Use the supplied "
    "tools with valid JSON arguments, ground every figure in tool "
    "results, and recover from tool errors by reading their hints. "
    "When all required information is available, stop calling tools "
    "and give a complete final answer."
)

RUN_HEADER = (
    "run_id",
    "created_at",
    "finished_at",
    "run_status",
    "mode",
    "model_id",
    "display_name",
    "provider",
    "model_key",
    "suite_id",
    "task_id",
    "task_title",
    "category",
    "task_status",
    "score",
    "max_score",
    "passed",
    "load_time_ms",
    "ttft_ms",
    "duration_ms",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "tokens_per_sec",
    "peak_ram_mb",
    "peak_vram_mb",
    "avg_cpu_percent",
    "avg_gpu_util_percent",
    "when_to_use",
    "error",
)

LEADERBOARD_HEADER = (
    "model_id",
    "display_name",
    "provider",
    "overall_score",
    "pass_rate",
    "avg_tokens_per_sec",
    "avg_ttft_ms",
    "peak_ram_mb",
    "peak_vram_mb",
    "best_category",
    "worst_category",
    "category_scores",
    "winner_tags",
    "when_to_use",
    "recommended_for",
    "avoid_for",
)

WINNER_TAGS = (
    "best_overall",
    "best_seo_analytics_mcp",
    "best_coding_bugfix",
    "best_ui_planning",
    "best_ideation",
    "best_multi_tool",
    "best_3d_blender",
    "best_system1_decisions",
    "fastest_model",
    "lightest_footprint",
)


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_cell(text: str) -> str:
    """Neutralize spreadsheet formulas in model-controlled cell text."""
    if text and text[0] in _FORMULA_PREFIXES:
        return f"'{text}"
    return text


def _number(value: Any, digits: int = 2) -> str:
    if value is None or value == "":
        return ""
    try:
        rendered = f"{round(float(value), digits):g}"
    except (TypeError, ValueError):
        rendered = str(value)
    return _safe_cell(rendered)


def _text(value: Any) -> str:
    return "" if value is None else _safe_cell(str(value))


def _boolean(value: Any) -> str:
    return "yes" if value else "no"


def _profile_map(profiles: Iterable[Mapping[str, Any]]) -> dict[str, Mapping[str, Any]]:
    return {str(profile.get("model_id", "")): profile for profile in profiles}


def export_run_csv(
    run: Mapping[str, Any],
    task_results: Sequence[Mapping[str, Any]],
    profiles: Iterable[Mapping[str, Any]] = (),
) -> str:
    """Return a UTF-8 CSV string with one row per task result in a run."""
    profiles_by_model = _profile_map(profiles)
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(RUN_HEADER)
    for row in task_results:
        raw_model_id = str(row.get("model_id") or "")
        model_id = _text(raw_model_id)
        profile = profiles_by_model.get(raw_model_id, {})
        writer.writerow(
            [
                _text(run.get("id")),
                _text(run.get("created_at")),
                _text(run.get("finished_at")),
                _text(run.get("status")),
                _text(run.get("mode")),
                model_id,
                _text(profile.get("display_name") or raw_model_id.split(":", 1)[-1]),
                _text(row.get("provider")),
                _text(row.get("model_key")),
                _text(row.get("suite_id")),
                _text(row.get("task_id")),
                _text(row.get("task_title")),
                _text(row.get("category")),
                _text(row.get("status")),
                _number(row.get("score")),
                _number(row.get("max_score")),
                _boolean(row.get("passed")),
                _number(row.get("load_time_ms")),
                _number(row.get("ttft_ms")),
                _number(row.get("duration_ms")),
                _number(row.get("prompt_tokens"), 0),
                _number(row.get("completion_tokens"), 0),
                _number(row.get("total_tokens"), 0),
                _number(row.get("tokens_per_sec")),
                _number(row.get("peak_ram_mb")),
                _number(row.get("peak_vram_mb")),
                _number(row.get("avg_cpu_percent")),
                _number(row.get("avg_gpu_util_percent")),
                _text(profile.get("when_to_use")),
                _text(row.get("error")),
            ]
        )
    return buffer.getvalue()


def export_leaderboard_csv(report: Mapping[str, Any]) -> str:
    """Return a UTF-8 CSV string comparing all models in a leaderboard report."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(LEADERBOARD_HEADER)
    for profile in report.get("profiles", []):
        categories = profile.get("category_scores") or {}
        ranked = sorted(categories.items(), key=lambda item: item[1], reverse=True)
        tags = [
            tag
            for tag in WINNER_TAGS
            if winner_for(report, tag, str(profile.get("model_id")))
        ]
        writer.writerow(
            [
                _text(profile.get("model_id")),
                _text(profile.get("display_name")),
                _text(profile.get("provider")),
                _number(profile.get("overall_score")),
                _number(profile.get("pass_rate"), 1),
                _number(profile.get("avg_tokens_per_sec")),
                _number(profile.get("avg_ttft_ms")),
                _number(profile.get("peak_ram_mb")),
                _number(profile.get("peak_vram_mb")),
                ranked[0][0] if ranked else "",
                ranked[-1][0] if ranked else "",
                csv_field(categories),
                ";".join(tags),
                _text(profile.get("when_to_use")),
                ";".join(profile.get("recommended_for") or []),
                ";".join(profile.get("avoid_for") or []),
            ]
        )
    return buffer.getvalue()


def csv_field(value: Any) -> str:
    """Serialize a nested value as a compact JSON string for one CSV cell."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _fence_block(text: str, lang: str = "") -> str:
    """Wrap text in a fence longer than any backtick run inside *text*."""
    runs = re.findall(r"`+", text)
    width = max([3, *(len(run) for run in runs)]) + 1
    fence = "`" * width
    return f"{fence}{lang}\n{text}\n{fence}"


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError:
        return None


def _pretty_json(raw: Any, fallback: str = "{}") -> str:
    if raw is None or raw == "":
        return fallback
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            return json.dumps(parsed, indent=2, ensure_ascii=False)
        except (TypeError, ValueError):
            return raw
    return json.dumps(raw, indent=2, ensure_ascii=False)


def _telemetry_by_task(
    samples: Sequence[Mapping[str, Any]],
) -> dict[tuple[str, str], dict[str, Any]]:
    grouped: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for sample in samples:
        key = (str(sample.get("model_id") or ""), str(sample.get("task_id") or ""))
        grouped.setdefault(key, []).append(sample)
    stats: dict[tuple[str, str], dict[str, Any]] = {}
    for key, rows in grouped.items():
        ram = [float(r["ram_used_mb"]) for r in rows if r.get("ram_used_mb") is not None]
        vram = [float(r["vram_used_mb"]) for r in rows if r.get("vram_used_mb") is not None]
        cpu = [float(r["cpu_percent"]) for r in rows if r.get("cpu_percent") is not None]
        gpu = [float(r["gpu_util_percent"]) for r in rows if r.get("gpu_util_percent") is not None]
        temp = [float(r["gpu_temp_c"]) for r in rows if r.get("gpu_temp_c") is not None]
        stats[key] = {
            "sample_count": len(rows),
            "ram_min_mb": round(min(ram), 1) if ram else None,
            "ram_max_mb": round(max(ram), 1) if ram else None,
            "vram_min_mb": round(min(vram), 1) if vram else None,
            "vram_max_mb": round(max(vram), 1) if vram else None,
            "cpu_max_percent": round(max(cpu), 1) if cpu else None,
            "gpu_max_percent": round(max(gpu), 1) if gpu else None,
            "temp_min_c": round(min(temp), 1) if temp else None,
            "temp_max_c": round(max(temp), 1) if temp else None,
        }
    return stats


def _fmt_num(value: Any, digits: int = 2, suffix: str = "") -> str:
    if value is None or value == "":
        return "n/a"
    try:
        rendered = f"{round(float(value), digits):g}"
    except (TypeError, ValueError):
        rendered = str(value)
    return f"{rendered}{suffix}"


def task_prompts(task_id: str) -> tuple[str, str]:
    """Return the exact (system_prompt, user_prompt) pair for a benchmark task."""
    try:
        task = get_task(task_id)
    except KeyError:
        task = None
    if task is None:
        return ("Unknown (task definition not found)", "")
    if task.system1_payload is not None:
        return (
            "System 1 Decision Endpoint (/v1/systemone) or Structured JSON Fallback",
            _pretty_json(task.system1_payload),
        )
    sys_prompt = _SYSTEM_TOOL_PROMPT if task.uses_tools else _SYSTEM_STANDARD_PROMPT
    user_prompt = task.prompt + (f"\n\nFIXTURE:\n{task.fixture}" if task.fixture else "")
    return sys_prompt, user_prompt


_task_prompts = task_prompts


def enrich_task_prompts(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Attach verbatim system_prompt and user_prompt fields onto stored task rows."""
    enriched: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        sys_prompt, user_prompt = task_prompts(str(item.get("task_id") or ""))
        item.setdefault("system_prompt", sys_prompt)
        item.setdefault("user_prompt", user_prompt)
        enriched.append(item)
    return enriched


def export_run_ai_review(
    run: Mapping[str, Any],
    task_results: Sequence[Mapping[str, Any]],
    report: Mapping[str, Any],
    hardware: Mapping[str, Any] | None = None,
    telemetry_samples: Sequence[Mapping[str, Any]] = (),
) -> str:
    """Build a frontier-LLM verification and workload-recommendation packet."""
    lines: list[str] = []
    session_label = str(run.get("session_name") or "").strip() or f"Run {run.get('id')}"

    lines.extend(
        [
            f"# AI Local Bench — Frontier LLM Audit & Workload Fit Packet",
            "",
            "## Reviewer Instructions (Read First)",
            "You are acting as an independent senior benchmark auditor and systems performance advisor.",
            "Analyze the complete benchmark session below and answer ALL four sections accurately based strictly on the recorded evidence:",
            "1. **Score & Rubric Verification:** For every task execution below, inspect the verbatim `System Prompt`, `User Prompt`, `Tool Trace`, `Deterministic Score Breakdown`, and `Model Raw Output`. Confirm whether the automated score (`score / max_score` and `passed`) is fair and accurate, and explicitly flag any over-scoring, under-scoring, missed requirements, or evaluator bugs (suggesting the corrected score if any differs).",
            "2. **Hardware Fit & Resource Efficiency Audit:** Review the host CPU, RAM, NVIDIA GPU VRAM, GPU temperature, peak per-task consumption, TTFT (prompt processing latency), decode time, inter-task timing gaps, and token throughput (`tok/s`). Identify hardware bottlenecks (CPU-bound offload, VRAM ceiling, KV-cache pressure, slow prefill, or thermal throttling).",
            "3. **Best Workload & Task Recommendations:** Based on verified output quality + speed + hardware footprint, specify the **exact tasks and production use cases** each model is best suited for on this specific machine, which workloads to avoid, and actionable configuration tips (quantization, runtime Engine/Unsloth vs native, context size).",
            "4. **Final Verdict Table:** Summarize Verified Score vs Recorded Score per task, Model Ranking, and Top Recommendation.",
            "",
        ]
    )

    lines.append("## Host Hardware Capabilities")
    if hardware:
        ram_total_gb = (
            round(float(hardware["ram_total_mb"]) / 1024.0, 2)
            if hardware.get("ram_total_mb") is not None
            else None
        )
        vram_total_mb = hardware.get("vram_total_mb")
        lines.extend(
            [
                f"- **CPU:** {hardware.get('cpu_cores') or '?'} logical cores @ {_fmt_num(hardware.get('cpu_freq_mhz'), 0, ' MHz')} (current util: {_fmt_num(hardware.get('cpu_percent'), 1, '%')})",
                f"- **System RAM:** {_fmt_num(ram_total_gb, 2, ' GB')} total ({_fmt_num(hardware.get('ram_total_mb'), 0, ' MB')}), available snapshot: {_fmt_num(hardware.get('ram_available_mb'), 0, ' MB')}",
                f"- **GPU:** {hardware.get('gpu_name') or 'None'} ({hardware.get('gpu_backend') or 'none'}) · VRAM total: {_fmt_num(vram_total_mb, 0, ' MB')} · Current temp: {_fmt_num(hardware.get('gpu_temp_c'), 0, ' C')}",
                "",
            ]
        )
    else:
        lines.extend(["- Host hardware snapshot unavailable.", ""])

    run_start = _parse_iso(run.get("created_at"))
    run_end = _parse_iso(run.get("finished_at"))
    total_wall_s = (
        round((run_end - run_start).total_seconds(), 2)
        if run_start and run_end
        else None
    )
    lines.extend(
        [
            "## Session & Run Metadata",
            f"- **Session Name:** {session_label}",
            f"- **Run ID:** `{run.get('id')}`",
            f"- **Status:** `{run.get('status')}` | **Mode:** `{run.get('mode')}` | **Execution Runtime:** `{run.get('execution_provider') or 'native'}`",
            f"- **Started At:** `{run.get('created_at')}` | **Finished At:** `{run.get('finished_at') or 'n/a'}` | **Total Wall Time:** {_fmt_num(total_wall_s, 2, ' s')}",
            f"- **Run Summary JSON:** `{json.dumps(run.get('summary') or {}, ensure_ascii=False)}`",
            "",
        ]
    )

    profiles = report.get("profiles") or []
    if profiles:
        lines.append("## Recorded Model Summary (Automated Advisor)")
        for profile in profiles:
            lines.extend(
                [
                    f"### Model: `{profile.get('model_id')}` ({profile.get('provider')})",
                    f"- **Overall Score:** {_fmt_num(profile.get('overall_score'), 1, ' / 100')} | **Pass Rate:** {_fmt_num(profile.get('pass_rate'), 1, '%')} | **Avg Throughput:** {_fmt_num(profile.get('avg_tokens_per_sec'), 1, ' tok/s')} | **Avg TTFT:** {_fmt_num(profile.get('avg_ttft_ms'), 0, ' ms')}",
                    f"- **Peak RAM:** {_fmt_num(profile.get('peak_ram_mb'), 0, ' MB')} | **Peak VRAM:** {_fmt_num(profile.get('peak_vram_mb'), 0, ' MB')}",
                    f"- **Recommended For:** {', '.join(profile.get('recommended_for') or []) or 'None'}",
                    f"- **Avoid For:** {', '.join(profile.get('avoid_for') or []) or 'None'}",
                    f"- **Category Scores:** `{json.dumps(profile.get('category_scores') or {}, ensure_ascii=False)}`",
                    "",
                ]
            )

    telemetry_map = _telemetry_by_task(telemetry_samples)
    lines.append(f"## Complete Task-by-Task Forensic Trace ({len(task_results)} Task Executions)")
    lines.append("")

    prev_finished_at: datetime | None = run_start
    for idx, row in enumerate(task_results, start=1):
        model_id = str(row.get("model_id") or "")
        task_id = str(row.get("task_id") or "")
        finished_dt = _parse_iso(row.get("created_at"))
        duration_ms = float(row.get("duration_ms") or 0.0)
        ttft_ms = float(row.get("ttft_ms") or 0.0)
        decode_ms = max(0.0, duration_ms - ttft_ms) if duration_ms > 0 else None

        inter_task_gap_ms: float | None = None
        if prev_finished_at is not None and finished_dt is not None:
            est_task_start = finished_dt.timestamp() * 1000.0 - duration_ms
            prev_end = prev_finished_at.timestamp() * 1000.0
            inter_task_gap_ms = max(0.0, est_task_start - prev_end)
        if finished_dt is not None:
            prev_finished_at = finished_dt

        tel = telemetry_map.get((model_id, task_id), {})
        sys_prompt, user_prompt = task_prompts(task_id)

        lines.extend(
            [
                f"### [{idx}/{len(task_results)}] `{model_id}` — {row.get('task_title') or task_id} (`{task_id}`)",
                f"- **Suite / Category:** `{row.get('suite_id')}` / `{row.get('category')}` | **Status:** `{row.get('status')}` | **Passed:** `{bool(row.get('passed'))}` | **Recorded Score:** **{_fmt_num(row.get('score'), 1)} / {_fmt_num(row.get('max_score'), 0)}**",
                f"- **Timing Breakdown:** Load: {_fmt_num(row.get('load_time_ms'), 0, ' ms')} | Inter-task gap before start: {_fmt_num(inter_task_gap_ms, 0, ' ms')} | Prompt Time (TTFT): {_fmt_num(ttft_ms, 0, ' ms')} | Decode Time: {_fmt_num(decode_ms, 0, ' ms')} | Total Task Duration: {_fmt_num(duration_ms, 0, ' ms')} | Completed At: `{row.get('created_at')}`",
                f"- **Tokens & Speed:** Prompt tokens: {_fmt_num(row.get('prompt_tokens'), 0)} | Completion tokens: {_fmt_num(row.get('completion_tokens'), 0)} | Total tokens: {_fmt_num(row.get('total_tokens'), 0)} | Speed: **{_fmt_num(row.get('tokens_per_sec'), 2, ' tok/s')}**",
                f"- **Hardware Telemetry ({tel.get('sample_count', 0)} samples):** Peak RAM: {_fmt_num(row.get('peak_ram_mb'), 0, ' MB')} (range {_fmt_num(tel.get('ram_min_mb'), 0)}–{_fmt_num(tel.get('ram_max_mb'), 0)} MB) | Peak VRAM: {_fmt_num(row.get('peak_vram_mb'), 0, ' MB')} (range {_fmt_num(tel.get('vram_min_mb'), 0)}–{_fmt_num(tel.get('vram_max_mb'), 0)} MB) | Avg CPU: {_fmt_num(row.get('avg_cpu_percent'), 1, '%')} (max {_fmt_num(tel.get('cpu_max_percent'), 1, '%')}) | Avg GPU: {_fmt_num(row.get('avg_gpu_util_percent'), 1, '%')} (max {_fmt_num(tel.get('gpu_max_percent'), 1, '%')}) | GPU Temp: {_fmt_num(tel.get('temp_min_c'), 0)}–{_fmt_num(tel.get('temp_max_c'), 0, ' C')}",
            ]
        )
        if row.get("error"):
            lines.append(f"- **Execution Error:** `{row.get('error')}`")
        lines.extend(
            [
                "",
                "**System Prompt:**",
                _fence_block(sys_prompt, "text"),
                "",
                "**User Prompt / Task Input:**",
                _fence_block(user_prompt or "(unavailable)", "text"),
                "",
                "**Deterministic Score Breakdown JSON:**",
                _fence_block(_pretty_json(row.get("score_breakdown_json"), "{}"), "json"),
                "",
                "**Tool Calls & Results Trace JSON:**",
                _fence_block(_pretty_json(row.get("tool_trace_json"), "[]"), "json"),
                "",
                "**Model Raw Output:**",
                _fence_block(str(row.get("raw_output") or ""), "text"),
                "",
                "---",
                "",
            ]
        )

    return "\n".join(lines)
