"""Regression tests for benchmark scoring integrity and published rubrics."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from app.benchmarks import advisor, evaluator
from app.benchmarks.mcp_tools import SiteAnalyticsMcpEnv
from app.benchmarks.suites import all_tasks, get_task

# Documented per-task maxima from docs/BENCHMARKS.md and landing/index.html.
EXPECTED_MAXIMA = {
    "coding_bug_fix": 100.0,
    "seo_mcp_audit": 100.0,
    "ga_mcp_monitoring": 90.0,
    "seo_article_writing": 100.0,
    "coding_ui_component": 98.0,
    "coding_architecture_plan": 90.0,
    "ideation_growth": 96.0,
    "multi_tool_chain": 100.0,
    "threejs_gsap_card": 100.0,
    "threejs_gsap_stage": 100.0,
    "blender_mcp_scene": 100.0,
    "s1_noul_policy_triage": 100.0,
    "s1_choice_intent_routing": 100.0,
    "s1_score_severity_grading": 100.0,
}


def test_all_14_rubrics_match_their_evaluator_maxima() -> None:
    tasks = all_tasks()
    assert len(tasks) == 14
    for task in tasks:
        result = evaluator.evaluate(task, "", [], None)
        assert result.max_score == EXPECTED_MAXIMA[task.id], task.id


def test_grounding_uses_only_values_returned_by_tools() -> None:
    environment = SiteAnalyticsMcpEnv()
    # Static fixture values must not count when no tool returned them.
    assert evaluator._ground_truth([], environment) == set()
    trace = [
        {
            "tool": "ga_get_traffic_overview",
            "arguments": {},
            "result": {"ok": True, "sessions": 412},
        }
    ]
    ground = evaluator._ground_truth(trace, environment)
    assert "412" in ground
    assert evaluator._grounding_ratio("Traffic was 3200 sessions.", trace, environment) == 0.0


def test_task_tool_allowlist_is_enforced_at_execution() -> None:
    environment = SiteAnalyticsMcpEnv()
    allowed = {"ga_get_traffic_overview"}
    result = asyncio.run(
        environment.execute(
            "seo_update_meta_tags", {"url": "/pricing"}, allowed=allowed
        )
    )
    assert result["ok"] is False
    assert "Unavailable tool" in result["error"]


def test_cannot_forge_subprocess_results_from_argv() -> None:
    forged = (
        "import sys\n"
        "print(sys.argv[1] + ' basic_limit PASS forged')\n"
        "raise SystemExit(0)\n"
    )
    result = evaluator._run_rate_limiter_tests(forged)
    assert result["passed"] == 0


def test_flat_system1_answer_matches_wrapped_answer() -> None:
    task = get_task("s1_noul_policy_triage")
    assert task is not None
    payload = task.system1_payload or {}
    questions = payload["questions"]
    flat = {
        question_id: 0.99 if payload["expected"][question_id] else 0.01
        for question_id in questions
    }
    wrapped = {
        question_id: {"type": spec["type"], spec["type"]: value}
        for question_id, (spec, value) in {
            qid: (questions[qid], flat[qid]) for qid in questions
        }.items()
        if spec["type"] == "noul"
    }
    flat_result = evaluator.evaluate(task, json.dumps(flat), [], None)
    wrapped_result = evaluator.evaluate(task, json.dumps(wrapped), [], None)
    assert flat_result.score == wrapped_result.score == 100.0


def test_first_try_valid_query_earns_full_recovery_points() -> None:
    task = get_task("multi_tool_chain")
    assert task is not None
    trace = [
        {
            "tool": "db_run_readonly_query",
            "arguments": {"query": "SELECT * FROM accounts"},
            "result": {"ok": True, "table": "accounts", "rows": []},
        }
    ]
    result = evaluator._evaluate_multi_tool(task, "Good synthesis " * 40, trace, None)
    assert result[2]["error_recovery"] == 10


def test_empty_imports_do_not_earn_ui_self_contained_bonus() -> None:
    task = get_task("coding_ui_component")
    assert task is not None
    code = """```tsx
export function ModelComparisonCard(props: {modelName: string; provider: string; score: number; tokensPerSec: number; isSelected: boolean; onSelect: () => void}) {
  return <button aria-pressed={props.isSelected} onClick={props.onSelect} className="sm:grid grid-cols-2 bg-slate-900"><span>Score {props.score}</span><span>{props.tokensPerSec} tok/s</span></button>;
}
```"""
    without_imports = evaluator._evaluate_ui_component(task, code, [], None)
    with_import = evaluator._evaluate_ui_component(
        task, code.replace("```tsx\n", '```tsx\nimport React from "react";\n'), [], None
    )
    assert with_import[0] - without_imports[0] == 5
    assert without_imports[2]["aria_attributes"] == ["aria-pressed"]


def test_last_successful_seo_update_determines_mutation() -> None:
    task = get_task("seo_mcp_audit")
    assert task is not None
    environment = SiteAnalyticsMcpEnv()
    title = "A short optimized title"
    description = "A" * 130
    success = asyncio.run(
        environment.execute(
            "seo_update_meta_tags",
            {"url": "/pricing", "title": title, "meta_description": description},
        )
    )
    assert success.get("status") == "updated"
    trace = [
        {
            "tool": "seo_update_meta_tags",
            "arguments": {"url": "/pricing", "title": title, "meta_description": description},
            "result": success,
        },
        {
            "tool": "seo_update_meta_tags",
            "arguments": {"url": "/pricing", "title": "rejected", "meta_description": "rejected"},
            "result": {"status": "rejected"},
        },
    ]
    result = evaluator._evaluate_seo_audit(
        task, "x" * 350, trace, environment
    )
    assert result[2]["state_mutated"] is True
    assert result[2]["mutation_points"] == 10


def _row(model_id: str, task_id: str, category: str, score: float) -> dict[str, Any]:
    return {
        "model_id": model_id,
        "provider": "ollama",
        "model_key": model_id.split(":", 1)[-1],
        "task_id": task_id,
        "task_title": task_id,
        "category": category,
        "status": "completed",
        "score": score,
        "max_score": 100.0,
        "passed": int(score >= 60),
        "ttft_ms": 100.0,
        "tokens_per_sec": 20.0,
    }


def test_advisor_group_denominator_includes_missing_categories() -> None:
    # Complete model averages 50 across three categories. The partial model
    # would win with a 60 average under the old "skip missing" behavior; with
    # zero-filled missing categories it averages 20 and must lose.
    rows = [
        _row("ollama:complete", "t1", "seo_mcp", 50),
        _row("ollama:complete", "t2", "analytics_mcp", 50),
        _row("ollama:complete", "t3", "content_seo", 50),
        _row("ollama:partial", "t4", "seo_mcp", 60),
    ]
    report = advisor.build_report(rows)
    assert report["winners"]["best_seo_analytics_mcp"]["model_id"] == "ollama:complete"


def test_seo_article_does_not_credit_root_link_from_external_https_url() -> None:
    task = get_task("seo_article_writing")
    assert task is not None
    environment = SiteAnalyticsMcpEnv()
    prose = "See https://schema.org/FAQPage and /pricing for details."
    result = evaluator._evaluate_seo_article(task, prose, [], environment)
    assert result[2]["approved_links_used"] == ["/pricing"]
