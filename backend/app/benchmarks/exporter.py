"""UTF-8 CSV exports for single runs and the global leaderboard."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from app.benchmarks.advisor import winner_for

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
