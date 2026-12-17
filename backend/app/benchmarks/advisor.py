"""Builds the 'When to Use Each Model' recommendation report."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from app.db import Database

CATEGORY_GROUPS: dict[str, tuple[str, ...]] = {
    "best_seo_analytics_mcp": ("seo_mcp", "analytics_mcp", "content_seo"),
    "best_coding_bugfix": ("coding_bugfix",),
    "best_ui_planning": ("coding_ui", "planning"),
    "best_ideation": ("ideation",),
    "best_multi_tool": ("multi_tool",),
    "best_3d_blender": ("scene_3d_web", "blender_mcp"),
    "best_system1_decisions": ("system1_noul", "system1_choice", "system1_score"),
}

CATEGORY_LABELS: dict[str, str] = {
    "seo_mcp": "SEO audits and meta-tag optimization",
    "analytics_mcp": "Google Analytics diagnosis",
    "content_seo": "SEO article writing with structured data",
    "coding_bugfix": "correcting real Python defects",
    "coding_ui": "accessible React UI implementation",
    "planning": "concrete system architecture planning",
    "ideation": "distinct product growth experiments",
    "multi_tool": "chained enterprise tool calling and error recovery",
    "scene_3d_web": "Three.js and GSAP 3D scene implementation",
    "blender_mcp": "Blender MCP scene setup, animation, and rendering",
    "system1_noul": "noul probability decisions on support and security events",
    "system1_choice": "choice-based routing decisions across departments",
    "system1_score": "score-based severity grading of production incidents",
    "system1_decisions": "System 1 noul, choice, and score decisions",
    "seo_analytics_mcp": "combined SEO and analytics work",
    "ui_planning": "UI implementation and technical planning",
}


def _float(row: Mapping[str, Any], key: str) -> float:
    try:
        value = row.get(key)
        return float(value) if value is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _normalized_score(row: Mapping[str, Any]) -> float:
    maximum = _float(row, "max_score")
    score = _float(row, "score")
    return score / maximum * 100.0 if maximum > 0 else score


def _display_name(model_id: str, models: Mapping[str, Mapping[str, Any]]) -> str:
    model = models.get(model_id)
    if model is None:
        return model_id.split(":", 1)[-1]
    return str(model.get("display_name") or model.get("model_key") or model_id)


def _round(value: float, digits: int = 2) -> float:
    return round(value, digits)


async def load_latest_results(
    database: Database, limit_runs: int = 50
) -> list[dict[str, Any]]:
    """Return the newest result for each (model, task) pair across recent runs."""
    seen: set[tuple[str, str]] = set()
    latest: list[dict[str, Any]] = []
    for run in await database.list_runs(limit_runs):
        for row in await database.get_run_task_results(run["id"]):
            key = (str(row.get("model_id", "")), str(row.get("task_id", "")))
            if key in seen:
                continue
            seen.add(key)
            latest.append(row)
    return latest


def build_report(
    task_results: Iterable[Mapping[str, Any]],
    models: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Aggregate task rows into category winners and per-model usage advice."""
    model_map = {
        str(model.get("id")): model for model in (models or [])
    }
    all_rows = list(task_results)
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for row in all_rows:
        model_id = str(row.get("model_id", ""))
        if not model_id:
            continue
        grouped.setdefault(model_id, []).append(row)

    profiles: list[dict[str, Any]] = []
    for model_id in sorted(grouped):
        rows = grouped[model_id]
        scores = [_normalized_score(row) for row in rows]
        overall = sum(scores) / len(scores)
        passed_count = sum(1 for row in rows if row.get("passed"))
        categories: dict[str, list[float]] = {}
        for row, score in zip(rows, scores):
            category = str(row.get("category") or "uncategorized")
            categories.setdefault(category, []).append(score)
        category_scores = {
            name: _round(sum(values) / len(values)) for name, values in sorted(categories.items())
        }
        speeds = [_float(row, "tokens_per_sec") for row in rows]
        ttfts = [_float(row, "ttft_ms") for row in rows if _float(row, "ttft_ms") > 0]
        provider = str(rows[0].get("provider") or model_id.split(":", 1)[0])
        strengths = [
            category
            for category, value in sorted(category_scores.items())
            if value >= 75.0 and value >= overall - 2.0
        ][:3]
        if not strengths:
            strengths = sorted(
                category_scores,
                key=lambda name: category_scores[name],
                reverse=True,
            )[:1]
        weaknesses = [
            category
            for category, value in sorted(category_scores.items())
            if value < 60.0 or value <= overall - 15.0
        ][:3]
        recommended_for = [CATEGORY_LABELS.get(name, name) for name in strengths]
        avoid_for = [CATEGORY_LABELS.get(name, name) for name in weaknesses]
        display_name = _display_name(model_id, model_map)
        speed_note = (
            f" It streams at {_round(sum(speeds) / len(speeds), 1)} tokens/s with "
            f"{_round(sum(ttfts) / len(ttfts), 0)} ms to first token."
            if speeds and ttfts
            else ""
        )
        best_strength = strengths[0] if strengths else None
        if best_strength:
            opening = (
                f"Use {display_name} for {CATEGORY_LABELS.get(best_strength, best_strength)}; "
                f"it scored {_round(overall, 1)}/100 overall with a "
                f"{_round(passed_count / len(rows) * 100.0, 0)}% pass rate."
            )
        else:
            opening = (
                f"{display_name} has no measured category results; collect task runs "
                "before relying on it."
            )
        caution = (
            f" Avoid it for {', '.join(avoid_for)}."
            if avoid_for
            else " No measured weakness appeared in the fixed suites."
        )
        profiles.append(
            {
                "model_id": model_id,
                "display_name": display_name,
                "provider": provider,
                "overall_score": _round(overall),
                "pass_rate": _round(passed_count / len(rows) * 100.0, 1),
                "avg_tokens_per_sec": _round(sum(speeds) / len(speeds)) if speeds else 0.0,
                "avg_ttft_ms": _round(sum(ttfts) / len(ttfts)) if ttfts else 0.0,
                "peak_vram_mb": _round(
                    max((_float(row, "peak_vram_mb") for row in rows), default=0.0)
                ),
                "peak_ram_mb": _round(
                    max((_float(row, "peak_ram_mb") for row in rows), default=0.0)
                ),
                "category_scores": category_scores,
                "strengths": strengths,
                "weaknesses": weaknesses,
                "recommended_for": recommended_for,
                "avoid_for": avoid_for,
                "when_to_use": f"{opening}{speed_note}{caution}",
            }
        )

    def _winner(
        key: str,
        value: Callable[[Mapping[str, Any]], Any],
        *,
        higher: bool = True,
    ) -> dict[str, Any]:
        candidates = list(profiles)
        if not candidates:
            return {
                "key": key,
                "model_id": None,
                "display_name": None,
                "provider": None,
                "value": None,
            }
        chosen = (
            max(candidates, key=value)
            if higher
            else min(candidates, key=value)
        )
        measured = value(chosen)
        if isinstance(measured, (tuple, list)):
            measured = measured[0]
        return {
            "key": key,
            "model_id": chosen["model_id"],
            "display_name": chosen["display_name"],
            "provider": chosen["provider"],
            "value": _round(float(measured)),
        }

    def _group_value(profile: Mapping[str, Any], categories: tuple[str, ...]) -> float:
        # Missing categories score zero so a partial run cannot win a group.
        scores = profile.get("category_scores") or {}
        return sum(float(scores.get(name, 0.0)) for name in categories) / len(categories)

    winners: dict[str, Any] = {
        "best_overall": _winner(
            "best_overall", lambda profile: profile["overall_score"]
        ),
        "fastest_model": _winner(
            "fastest_model", lambda profile: profile["avg_tokens_per_sec"]
        ),
        "lightest_footprint": _winner(
            "lightest_footprint",
            lambda profile: (profile["peak_vram_mb"], profile["peak_ram_mb"]),
            higher=False,
        ),
    }
    for key, categories in CATEGORY_GROUPS.items():
        winners[key] = _winner(
            key, lambda profile, cats=categories: _group_value(profile, cats)
        )

    return {
        "generated_at": datetime.now().astimezone().isoformat(),
        "model_count": len(profiles),
        "task_count": len(all_rows),
        "winners": winners,
        "profiles": profiles,
    }


def winner_for(report: Mapping[str, Any], key: str, model_id: str) -> bool:
    """Whether a model holds a given category winner title."""
    winner = report.get("winners", {}).get(key) or {}
    return winner.get("model_id") == model_id
