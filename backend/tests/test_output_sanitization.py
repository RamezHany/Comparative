"""Regression tests for CSV formula neutralization and safe error output."""

from __future__ import annotations

from typing import Any

from app.benchmarks.exporter import export_leaderboard_csv, export_run_csv
from app.services.errors import safe_message


def test_run_export_neutralizes_formula_cells() -> None:
    results = [
        {
            "model_id": "=HYPERLINK(\"http://evil\")",
            "provider": "ollama",
            "model_key": "@SUM(A1:A9)",
            "suite_id": "suite",
            "task_id": "task",
            "task_title": "+cmd|'/c calc'!A1",
            "category": "-1+1",
            "status": "completed",
            "score": 90,
            "max_score": 100,
            "passed": 1,
            "error": "=1+1",
        }
    ]
    text = export_run_csv(
        {"id": "@run", "status": "completed"},
        results,
        profiles=[
            {
                "model_id": '=HYPERLINK("http://evil")',
                "display_name": "Evil Model",
                "when_to_use": "Use only in tests.",
            }
        ],
    )
    assert "'=HYPERLINK(" in text
    assert "'@SUM(A1:A9)" in text
    assert "'+cmd|'/c calc'!A1" in text
    assert "'=1+1" in text
    assert "Use only in tests." in text


def test_leaderboard_export_neutralizes_formula_cells() -> None:
    report = {
        "profiles": [
            {
                "model_id": "=HYPERLINK(\"http://evil\")",
                "display_name": "@weird",
                "provider": "ollama",
                "overall_score": 80.0,
                "pass_rate": 0.8,
                "avg_tokens_per_sec": 10.0,
                "avg_ttft_ms": 5.0,
                "peak_ram_mb": 100.0,
                "peak_vram_mb": 0.0,
                "best_category": "-bad",
                "worst_category": "",
                "category_scores": {},
                "winner_tags": [],
                "when_to_use": "=HYPERLINK(\"x\")",
                "recommended_for": "",
                "avoid_for": "",
            }
        ]
    }
    text = export_leaderboard_csv(report)
    assert "'=HYPERLINK(" in text
    assert "'@weird" in text
    assert text.count("'=HYPERLINK(") >= 1


def test_safe_error_hides_paths_and_commands() -> None:
    exc = RuntimeError("lms load /home/jean/.lmstudio failed: stderr --secret")
    message = safe_message(exc, "Model action")
    assert "/home/jean" not in message
    assert "lms load" not in message
    assert "--secret" not in message
    assert "Reference:" in message
