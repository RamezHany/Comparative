"""Deterministic automated scoring for the fixed benchmark tasks."""

from __future__ import annotations

import ast
import json
import re
import secrets
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, NamedTuple

from app.benchmarks.mcp_tools import BlenderMcpEnv, SiteAnalyticsMcpEnv, ToolEnvironment
from app.benchmarks.suites import BLENDER_MCP_TOOLS, BenchmarkTask

PASS_THRESHOLD = 60.0

_CODE_BLOCK = re.compile(r"```([A-Za-z0-9_+./-]*)\s*\n(.*?)```", re.DOTALL)
_DECISION_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)
_NUMERIC = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_NUMBERED_ITEM = re.compile(r"(?m)^\s*\d+[\.\)]\s+\S")


class Evaluation(NamedTuple):
    """Score on a 0-100 scale, its maximum, pass flag, and detailed breakdown."""

    score: float
    max_score: float
    passed: bool
    breakdown: dict[str, Any]


def evaluate(
    task: BenchmarkTask,
    output: str,
    tool_trace: list[dict[str, Any]] | None = None,
    environment: ToolEnvironment | None = None,
) -> Evaluation:
    """Evaluate one task and always return a bounded 0-100 score."""
    trace = tool_trace or []
    handlers = {
        "coding_bug_fix": _evaluate_bug_fix,
        "seo_mcp_audit": _evaluate_seo_audit,
        "ga_mcp_monitoring": _evaluate_ga_monitoring,
        "seo_article_writing": _evaluate_seo_article,
        "coding_ui_component": _evaluate_ui_component,
        "coding_architecture_plan": _evaluate_architecture_plan,
        "ideation_growth": _evaluate_ideation,
        "multi_tool_chain": _evaluate_multi_tool,
        "threejs_gsap_card": _evaluate_threejs_gsap_card,
        "threejs_gsap_stage": _evaluate_threejs_gsap_stage,
        "blender_mcp_scene": _evaluate_blender_mcp,
        "s1_noul_policy_triage": _evaluate_system1_decisions,
        "s1_choice_intent_routing": _evaluate_system1_decisions,
        "s1_score_severity_grading": _evaluate_system1_decisions,
    }
    handler = handlers.get(task.id, _evaluate_generic)
    score, max_score, breakdown = handler(task, output or "", trace, environment)
    score = round(max(0.0, min(float(score), float(max_score))), 2)
    return Evaluation(score, float(max_score), score >= PASS_THRESHOLD, breakdown)


def extract_code_blocks(text: str, language: str | None = None) -> list[str]:
    """Return fenced code blocks, optionally filtered by language tag."""
    blocks = [
        (tag.lower(), body.strip())
        for tag, body in _CODE_BLOCK.findall(text or "")
    ]
    if language is not None:
        blocks = [(tag, body) for tag, body in blocks if tag == language.lower()]
    return [body for _tag, body in blocks]


_WEB_CODE_LANGUAGES = ("tsx", "ts", "jsx", "js", "html")


def _web_code_block(output: str) -> str:
    """Return the first web code block in a canonical set of languages."""
    for language in _WEB_CODE_LANGUAGES:
        blocks = extract_code_blocks(output, language)
        if blocks:
            return blocks[0]
    return ""


def _scored(
    points: float, breakdown: dict[str, Any]
) -> tuple[float, float, dict[str, Any]]:
    """Clamp a rubric total to the bounded 0-100 range."""
    return round(max(0.0, min(points, 100.0)), 2), 100.0, breakdown


def _calls(trace: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [entry for entry in trace if entry.get("tool") == name]


def _arg(call: dict[str, Any], key: str, default: str = "") -> str:
    arguments = call.get("arguments")
    value = arguments.get(key, default) if isinstance(arguments, dict) else default
    return str(value).strip()


def _result(call: dict[str, Any]) -> dict[str, Any]:
    result = call.get("result")
    return result if isinstance(result, dict) else {}


def _norm_number(text: str) -> str:
    cleaned = text.replace(",", "").strip()
    if "." in cleaned:
        cleaned = cleaned.rstrip("0").rstrip(".")
    return cleaned or "0"


def _distinctive_numbers(text: str) -> set[str]:
    """Numeric claims large or precise enough to be meaningful fact checks."""
    result: set[str] = set()
    for raw in _NUMERIC.findall(text or ""):
        normalized = _norm_number(raw)
        if len(normalized) >= 3 or "." in normalized:
            result.add(normalized)
    return result


def _variants(value: Any) -> set[str]:
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, (int, float)):
        numeric = float(value)
        variants = {
            _norm_number(f"{numeric:g}"),
            _norm_number(f"{numeric:.2f}"),
            _norm_number(f"{numeric:.1f}"),
            _norm_number(f"{numeric * 100:.2f}"),
            _norm_number(f"{numeric * 100:.1f}"),
        }
        if isinstance(value, int):
            variants.add(_norm_number(f"{value:,}"))
        return variants
    if isinstance(value, str):
        return _distinctive_numbers(value)
    return set()


def _flatten_values(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [item for sub in value.values() for item in _flatten_values(sub)]
    if isinstance(value, (list, tuple)):
        return [item for sub in value for item in _flatten_values(sub)]
    return [value]


def _ground_truth(
    trace: list[dict[str, Any]], _environment: ToolEnvironment | None
) -> set[str]:
    """Collect numeric values actually returned by tools in this run's trace."""
    values: list[Any] = []
    for call in trace:
        values.extend(_flatten_values(_result(call)))
    ground: set[str] = set()
    for value in values:
        ground.update(_variants(value))
    return ground


def _grounding_ratio(
    output: str, trace: list[dict[str, Any]], environment: ToolEnvironment | None
) -> float:
    claims = _distinctive_numbers(output)
    if not claims:
        return 0.0
    ground = _ground_truth(trace, environment)
    return sum(1 for claim in claims if claim in ground) / len(claims)


def _present_figures(output: str, expected: set[str]) -> set[str]:
    claims = _distinctive_numbers(output)
    return expected & claims


_RATE_LIMITER_TESTS = '''
import importlib.util
import sys

token = "__BENCH_TOKEN__"
solution_path = sys.argv[1]
# The secret is embedded in this harness file, not exposed in argv or env.
sys.argv[1:] = []
spec = importlib.util.spec_from_file_location("solution", solution_path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
Limiter = module.SlidingWindowRateLimiter
checks = []


def check(name, function):
    try:
        function()
        checks.append((name, True, ""))
    except Exception as exc:
        checks.append((name, False, str(exc)))


def constructor_validation():
    for bad_limit in (0, -1):
        try:
            Limiter(bad_limit, 10.0)
        except ValueError:
            pass
        else:
            raise AssertionError("non-positive limit must raise ValueError")
    try:
        Limiter(2, 0)
    except ValueError:
        pass
    else:
        raise AssertionError("non-positive window must raise ValueError")


def basic_limit():
    limiter = Limiter(2, 10.0)
    assert limiter.allow("a", 0.0) is True
    assert limiter.allow("a", 1.0) is True
    assert limiter.allow("a", 2.0) is False
    assert limiter._events["a"] == [0.0, 1.0], limiter._events["a"]


def half_open_boundary():
    limiter = Limiter(2, 10.0)
    assert limiter.allow("a", 0.0) is True
    assert limiter.allow("a", 1.0) is True
    assert limiter.allow("a", 2.0) is False
    assert limiter.allow("a", 10.0) is True, "event exactly at cutoff must expire"
    assert limiter.allow("a", 10.5) is False


def stale_cleanup():
    limiter = Limiter(2, 10.0)
    assert limiter.allow("a", 0.0) is True
    assert limiter.allow("a", 5.0) is True
    assert limiter.allow("a", 11.0) is True
    assert limiter._events["a"] == [5.0, 11.0], limiter._events["a"]
    assert limiter.retry_after("a", 11.0) == 4.0, limiter.retry_after("a", 11.0)


def retry_after_calculation():
    limiter = Limiter(2, 10.0)
    assert limiter.allow("a", 0.0) is True
    assert limiter.allow("a", 1.0) is True
    assert limiter.retry_after("a", 2.0) == 8.0, limiter.retry_after("a", 2.0)
    assert limiter.retry_after("b", 2.0) == 0.0


for name, function in (
    ("constructor_validation", constructor_validation),
    ("basic_limit", basic_limit),
    ("half_open_boundary", half_open_boundary),
    ("stale_cleanup", stale_cleanup),
    ("retry_after_calculation", retry_after_calculation),
):
    check(name, function)

for name, passed, error in checks:
    print(f"{token} {name} {'PASS' if passed else 'FAIL'} {error}")
'''


def _run_rate_limiter_tests(code: str) -> dict[str, Any]:
    """Execute candidate code in a fresh subprocess with a five-second limit."""
    token = secrets.token_hex(8)
    with tempfile.TemporaryDirectory(prefix="bench_rate_limit_") as directory:
        root = Path(directory)
        solution = root / "solution.py"
        harness = root / "harness.py"
        solution.write_text(code, encoding="utf-8")
        harness.write_text(
            _RATE_LIMITER_TESTS.replace("__BENCH_TOKEN__", token), encoding="utf-8"
        )
        try:
            completed = subprocess.run(
                [sys.executable, "-I", str(harness), str(solution)],
                capture_output=True,
                text=True,
                timeout=5.0,
                cwd=directory,
            )
        except subprocess.TimeoutExpired:
            return {
                "passed": 0,
                "total": 5,
                "details": {"execution": "timed out after 5s"},
                "stderr": "",
            }
    passed: dict[str, bool] = {}
    for line in completed.stdout.splitlines():
        if not line.startswith(f"{token} "):
            continue
        parts = line.split(maxsplit=3)
        if len(parts) >= 3:
            passed[parts[1]] = parts[2] == "PASS"
    details = {name: "pass" if ok else "fail" for name, ok in passed.items()}
    return {
        "passed": sum(passed.values()),
        "total": 5,
        "details": details,
        "stderr": completed.stderr.strip()[:500],
    }


def _evaluate_bug_fix(
    _task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    blocks = extract_code_blocks(output, "python")
    breakdown: dict[str, Any] = {"python_block": False, "syntax_valid": False}
    if not blocks:
        return 0.0, 100.0, {**breakdown, "reason": "no python code block"}
    code = blocks[0]
    breakdown["python_block"] = True
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return 10.0, 100.0, {**breakdown, "reason": f"syntax error: {exc.msg}"}
    breakdown["syntax_valid"] = True
    classes = [node for node in tree.body if isinstance(node, ast.ClassDef)]
    has_api = any(
        node.name == "SlidingWindowRateLimiter"
        and any(
            isinstance(child, ast.FunctionDef)
            and child.name in {"__init__", "allow", "retry_after"}
            for child in node.body
        )
        for node in classes
    )
    api_points = 10 if has_api else 0
    result = _run_rate_limiter_tests(code)
    test_points = result["passed"] / result["total"] * 70
    breakdown.update(
        {
            "public_api": has_api,
            "public_api_points": api_points,
            "subprocess_tests": result,
            "subprocess_points": round(test_points, 2),
        }
    )
    return 20 + api_points + test_points, 100.0, breakdown


def _evaluate_seo_audit(
    _task: BenchmarkTask,
    output: str,
    trace: list[dict[str, Any]],
    environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    required = (
        "seo_get_page_audit",
        "seo_get_keyword_rankings",
        "seo_check_core_web_vitals",
        "seo_update_meta_tags",
    )
    called = {name: bool(_calls(trace, name)) for name in required}
    tool_points = 5 * sum(called.values())
    updates = _calls(trace, "seo_update_meta_tags")
    valid_update = any(
        _arg(call, "url") == "/pricing"
        and len(_arg(call, "title")) <= 60
        and 120 <= len(_arg(call, "meta_description")) <= 160
        and _result(call).get("status") == "updated"
        for call in updates
    )
    update_points = 25 if valid_update else 0
    state = environment.page_state("/pricing") if isinstance(
        environment, ToolEnvironment
    ) and hasattr(environment, "page_state") else None
    successful_updates = [
        call
        for call in updates
        if _result(call).get("status") == "updated" and _arg(call, "url") == "/pricing"
    ]
    mutated = bool(
        state
        and successful_updates
        and state.get("title") == _arg(successful_updates[-1], "title")
        and state.get("meta_description")
        == _arg(successful_updates[-1], "meta_description")
    )
    mutation_points = 10 if mutated else 0
    expected = _present_figures(output, {"412", "3200", "0.18", "54", "2400"})
    figure_points = min(len(expected), 5) * 3
    topics = ("H1", "canonical", "broken", "Core Web Vitals", "meta")
    topic_points = 3 * sum(
        1 for topic in topics if topic.lower() in output.lower()
    )
    explanation_points = 5 if len(output) >= 300 else 0
    grounding_points = 10 * _grounding_ratio(output, trace, environment)
    score = (
        tool_points
        + update_points
        + mutation_points
        + figure_points
        + topic_points
        + explanation_points
        + grounding_points
    )
    breakdown = {
        "required_tools": called,
        "tool_points": tool_points,
        "valid_meta_update": valid_update,
        "update_points": update_points,
        "state_mutated": mutated,
        "mutation_points": mutation_points,
        "figures_found": sorted(expected),
        "figure_points": figure_points,
        "topic_points": topic_points,
        "grounding_ratio": round(_grounding_ratio(output, trace, environment), 3),
    }
    return score, 100.0, breakdown


def _evaluate_ga_monitoring(
    _task: BenchmarkTask,
    output: str,
    trace: list[dict[str, Any]],
    environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    required = (
        "ga_get_traffic_overview",
        "ga_get_landing_pages",
        "ga_get_conversion_funnel",
        "ga_compare_periods",
    )
    called = {name: bool(_calls(trace, name)) for name in required}
    tool_points = 5 * sum(called.values())
    period_calls = [
        call
        for name in ("ga_get_traffic_overview", "ga_get_landing_pages")
        for call in _calls(trace, name)
        if _arg(call, "period") in {"last_30d", "prev_30d"}
    ]
    period_points = min(len(period_calls), 3) * 3
    funnel_devices = {
        _arg(call, "device").lower() for call in _calls(trace, "ga_get_conversion_funnel")
    }
    funnel_points = 4 * len(funnel_devices & {"mobile", "desktop"})
    figures = _present_figures(
        output,
        {"48200", "47800", "2.84", "3.41", "214", "388", "18400", "527", "401"},
    )
    figure_points = min(len(figures), 6) * 4
    diagnosis_points = 0
    text = output.lower()
    for term in ("mobile", "pricing", "checkout", "conversion"):
        if term in text:
            diagnosis_points += 3
    structure_points = 5 if len(output) >= 500 else 0
    grounding = _grounding_ratio(output, trace, environment)
    grounding_points = 12 * grounding
    score = (
        tool_points
        + period_points
        + funnel_points
        + figure_points
        + diagnosis_points
        + structure_points
        + grounding_points
    )
    breakdown = {
        "required_tools": called,
        "tool_points": tool_points,
        "period_calls": len(period_calls),
        "funnel_devices": sorted(funnel_devices),
        "figures_found": sorted(figures),
        "grounding_ratio": round(grounding, 3),
    }
    return score, 90.0, breakdown


def _evaluate_seo_article(
    _task: BenchmarkTask,
    output: str,
    trace: list[dict[str, Any]],
    environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    called = {
        name: bool(_calls(trace, name))
        for name in ("seo_get_keyword_rankings", "seo_get_internal_links")
    }
    tool_points = 10 * sum(called.values())
    h1 = re.findall(r"(?m)^#\s+\S.*$", output)
    h2 = re.findall(r"(?m)^##\s+\S.*$", output)
    h1_points = 5 if h1 and "local llm benchmarking" in h1[0].lower() else 0
    h2_points = 10 if len(h2) >= 3 else 0
    meta_title = re.search(r"(?im)^META TITLE:\s*(.+)$", output)
    meta_description = re.search(r"(?im)^META DESCRIPTION:\s*(.+)$", output)
    title_points = 5 if meta_title and len(meta_title.group(1).strip()) <= 60 else 0
    description_points = 0
    if meta_description and 120 <= len(meta_description.group(1).strip()) <= 160:
        description_points = 5
    approved_urls = set()
    if isinstance(environment, SiteAnalyticsMcpEnv):
        approved_urls = {link["url"] for link in environment.INTERNAL_LINKS}
    link_text = _CODE_BLOCK.sub("", output)
    used_links = {
        url
        for url in approved_urls
        if re.search(
            rf"(?<![A-Za-z0-9_:/.-]){re.escape(url)}(?![A-Za-z0-9_/-])",
            link_text,
        )
    }
    link_points = min(len(used_links), 2) * 5
    words = len(re.findall(r"\b[\w'-]+\b", output))
    word_points = 10 if words >= 500 else round(10 * words / 500, 2)
    json_ld_points = 0
    faq_valid = False
    for block in extract_code_blocks(output, "application/ld+json"):
        try:
            payload = json.loads(block)
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict) or payload.get("@type") != "FAQPage":
            continue
        entries = payload.get("mainEntity")
        if isinstance(entries, list) and len(entries) >= 3 and all(
            isinstance(item, dict)
            and item.get("name")
            and isinstance(item.get("acceptedAnswer"), dict)
            and item["acceptedAnswer"].get("text")
            for item in entries
        ):
            faq_valid = True
            break
    if faq_valid:
        json_ld_points = 25
    grounding_points = 10 * _grounding_ratio(output, trace, environment)
    score = (
        tool_points
        + h1_points
        + h2_points
        + title_points
        + description_points
        + link_points
        + word_points
        + json_ld_points
        + grounding_points
    )
    breakdown = {
        "required_tools": called,
        "h1": h1[:1],
        "h2_count": len(h2),
        "meta_title_length": len(meta_title.group(1).strip()) if meta_title else 0,
        "meta_description_length": len(meta_description.group(1).strip())
        if meta_description
        else 0,
        "approved_links_used": sorted(used_links),
        "word_count": words,
        "valid_faq_schema": faq_valid,
        "grounding_ratio": round(_grounding_ratio(output, trace, environment), 3),
    }
    return score, 100.0, breakdown


def _evaluate_ui_component(
    _task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    blocks = extract_code_blocks(output, "tsx")
    if not blocks:
        for language in ("typescript", "jsx", "ts", ""):
            blocks = extract_code_blocks(output, language)
            if blocks:
                break
    code = blocks[0] if blocks else ""
    breakdown: dict[str, Any] = {"tsx_block": bool(blocks)}
    if not blocks:
        return 0.0, 98.0, breakdown
    lowered = code.lower()
    typed_points = (
        10
        if any(token in code for token in ("interface ", "type Props", ": React.FC"))
        else 0
    )
    prop_names = (
        "modelname",
        "provider",
        "score",
        "tokenspersec",
        "isselected",
        "onselect",
    )
    prop_points = 2 * sum(1 for name in prop_names if name in lowered)
    component_points = 5 if "modelcomparisoncard" in lowered else 0
    aria_count = len(set(re.findall(r"aria-[a-z-]+", lowered)))
    aria_points = min(aria_count, 2) * 8
    button_points = 5 if "<button" in lowered else 0
    click_points = 5 if "onclick" in lowered else 0
    responsive_points = 10 if re.search(r"\b(sm|md|lg):grid", code) or (
        "grid" in lowered and re.search(r"\b(sm|md|lg):", code)
    ) else 0
    dark_points = 10 if re.search(r"(bg-(slate|gray|zinc)-[89]00|dark:)", code) else 0
    metric_points = 5 if "score" in lowered and re.search(r"tok|token", lowered) else 0
    imports = re.findall(r"from\s+['\"]([^'\"]+)['\"]", code)
    self_contained_points = (
        5 if imports and all(name.lower() == "react" for name in imports) else 0
    )
    score = (
        15
        + typed_points
        + prop_points
        + component_points
        + aria_points
        + button_points
        + click_points
        + responsive_points
        + dark_points
        + metric_points
        + self_contained_points
    )
    breakdown.update(
        {
            "typed_props": typed_points > 0,
            "prop_points": prop_points,
            "aria_attributes": sorted(set(re.findall(r"aria-[a-z-]+", lowered))),
            "responsive": responsive_points > 0,
            "dark_surface": dark_points > 0,
        }
    )
    return score, 98.0, breakdown


def _evaluate_architecture_plan(
    _task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    lowered = output.lower()
    sections = (
        "sqlite schema",
        "rest endpoint",
        "background worker",
        "idempoten",
        "retry polic",
        "edge case",
    )
    section_hits = {section: section in lowered for section in sections}
    section_points = 8 * sum(section_hits.values())
    sql_points = 10 if re.search(r"create\s+table", lowered) else 0
    json_points = 0
    for block in extract_code_blocks(output, "json"):
        try:
            json.loads(block)
        except (TypeError, ValueError):
            continue
        json_points = 10
        break
    detail_points = 12 if re.search(r"\b\d+\s*(s|sec|seconds|ms|minutes|attempts|days)\b", lowered) else 0
    sequence_points = 5 if "sequential" in lowered or "one model" in lowered else 0
    length_points = 5 if len(output) >= 1200 else 0
    score = (
        section_points
        + sql_points
        + json_points
        + detail_points
        + sequence_points
        + length_points
    )
    breakdown = {
        "sections": section_hits,
        "sql_schema": bool(sql_points),
        "valid_json_example": bool(json_points),
        "numeric_policy": bool(detail_points),
        "sequential_guarantee": bool(sequence_points),
    }
    return score, 90.0, breakdown


def _evaluate_ideation(
    _task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    items = _NUMBERED_ITEM.findall(output)
    count_points = 4 * min(len(items), 5)
    lowered = output.lower()
    fields = ("hypothesis", "implementation scope", "primary kpi", "impact vs effort")
    field_points = 4 * sum(1 for field in fields if field in lowered)
    names = [
        match.group(1).strip().lower()
        for line in output.splitlines()
        for match in [re.search(r"(?i)\bname:\s*(.+)", line)]
        if match is not None
    ]
    distinct_points = 10 if len(set(names)) >= 5 else 0
    numbers_points = 10 if len(_distinctive_numbers(output)) >= 5 else 0
    words = len(re.findall(r"\b[\w'-]+\b", output))
    word_points = 10 if words >= 400 else round(10 * words / 400, 2)
    ranking_points = 10 if all(str(index) in output for index in range(1, 6)) else 0
    effort_points = 10 if re.search(r"\b\d+\s*(day|days|engineering day)", lowered) else 0
    score = (
        count_points
        + field_points
        + distinct_points
        + numbers_points
        + word_points
        + ranking_points
        + effort_points
    )
    breakdown = {
        "experiment_count": len(items),
        "distinct_names": len(set(names)),
        "fields_present": {field: field in lowered for field in fields},
        "word_count": words,
    }
    return score, 96.0, breakdown


def _evaluate_multi_tool(
    _task: BenchmarkTask,
    output: str,
    trace: list[dict[str, Any]],
    environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    required = (
        "crm_lookup_customer",
        "billing_check_invoice",
        "db_run_readonly_query",
        "ga_query_funnel",
        "calendar_schedule_review",
        "slack_post_alert",
    )
    called = {name: bool(_calls(trace, name)) for name in required}
    tool_points = 5 * sum(called.values())
    crm_ok = any(
        _arg(call, "customer_id") == "ACC-1042"
        and _result(call).get("company") == "Northwind Labs"
        for call in _calls(trace, "crm_lookup_customer")
    )
    billing_ok = any(
        _arg(call, "invoice_id") == "INV-8821"
        and _result(call).get("amount_due_usd") == 14900
        for call in _calls(trace, "billing_check_invoice")
    )
    param_points = 5 * int(crm_ok) + 5 * int(billing_ok)
    db_calls = _calls(trace, "db_run_readonly_query")
    invalid_index = next(
        (
            index
            for index, call in enumerate(db_calls)
            if _result(call).get("schema_hint")
        ),
        None,
    )
    valid_query = any(
        _result(call).get("ok")
        and _result(call).get("table") in {"accounts", "subscriptions"}
        for call in db_calls
    )
    # A successful query earns full recovery points regardless of whether the
    # model first hit a schema hint: first-try success must not be penalized.
    recovery_points = 10 if valid_query else 0
    calendar_ok = any(
        bool(_arg(call, "attendees"))
        and bool(_arg(call, "datetime"))
        and _result(call).get("status") == "scheduled"
        for call in _calls(trace, "calendar_schedule_review")
    )
    slack_ok = any(
        "#revenue-alerts" in _arg(call, "channel")
        and _result(call).get("status") == "posted"
        for call in _calls(trace, "slack_post_alert")
    )
    action_points = 8 * int(calendar_ok) + 4 * int(slack_ok)
    figures = _present_figures(
        output, {"14900", "41", "18", "78.16", "42", "6120", "980", "214"}
    )
    figure_points = min(len(figures), 5) * 4
    text = output.lower()
    synthesis_points = sum(
        1 for term in ("northwind labs", "acc-1042", "recovery", "checkout")
        if term in text
    ) * 2
    grounding_points = 10 * _grounding_ratio(output, trace, environment)
    score = (
        tool_points
        + param_points
        + recovery_points
        + action_points
        + figure_points
        + synthesis_points
        + grounding_points
    )
    breakdown = {
        "required_tools": called,
        "crm_parameters_valid": crm_ok,
        "billing_parameters_valid": billing_ok,
        "error_recovery": recovery_points,
        "invalid_db_query_index": invalid_index,
        "calendar_scheduled": calendar_ok,
        "slack_posted": slack_ok,
        "figures_found": sorted(figures),
        "grounding_ratio": round(_grounding_ratio(output, trace, environment), 3),
    }
    return score, 100.0, breakdown


def _evaluate_threejs_gsap_card(
    _task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    """Score the small Three.js + GSAP card against a 100-point rubric."""
    code = _web_code_block(output)
    breakdown: dict[str, Any] = {"web_code_block": bool(code)}
    if not code:
        return _scored(0.0, {**breakdown, "reason": "no web code block"})
    lowered = code.lower()
    threejs_hits = {
        "scene": bool(re.search(r"\bnew\s+(?:THREE\.)?Scene\s*\(", code)),
        "camera": bool(re.search(r"\bnew\s+(?:THREE\.)?PerspectiveCamera\s*\(", code)),
        "renderer": "webglrenderer" in lowered,
        "mesh": bool(re.search(r"\bnew\s+(?:THREE\.)?Mesh\s*\(", code))
        and "geometry" in lowered
        and "material" in lowered,
        "light": bool(re.search(r"\w+Light\s*\(", code)),
    }
    gsap_hits = {
        "tween": bool(re.search(r"\bgsap\.to\s*\(", code)),
        "timeline": bool(re.search(r"\bgsap\.timeline\s*\(", code)),
        "duration": "duration" in lowered,
        "ease": "ease" in lowered,
        "transform": any(
            token in lowered for token in ("rotation", "position", "scale")
        ),
        "gsap_reference": "gsap" in lowered,
    }
    lifecycle_hits = {
        "animation_loop": "requestanimationframe" in lowered,
        "resize": "resize" in lowered or "innerwidth" in lowered,
        "dispose": "dispose(" in lowered,
        "cleanup": "removeeventlistener" in lowered
        or "cancelanimationframe" in lowered,
    }
    score = (
        15
        + 7 * sum(threejs_hits.values())
        + 5 * sum(gsap_hits.values())
        + 5 * sum(lifecycle_hits.values())
    )
    breakdown.update(
        {
            "threejs_hits": threejs_hits,
            "gsap_hits": gsap_hits,
            "lifecycle_hits": lifecycle_hits,
        }
    )
    return _scored(score, breakdown)


def _evaluate_threejs_gsap_stage(
    _task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    """Score the medium interactive Three.js + GSAP stage against a 100-point rubric."""
    code = _web_code_block(output)
    breakdown: dict[str, Any] = {"web_code_block": bool(code)}
    if not code:
        return _scored(0.0, {**breakdown, "reason": "no web code block"})
    lowered = code.lower()
    non_empty_lines = [line for line in code.splitlines() if line.strip()]
    depth_ok = len(non_empty_lines) >= 25
    depth_points = 5 + (10 if depth_ok else 0)

    primitives = {
        name
        for name in (
            "boxgeometry",
            "spheregeometry",
            "cylindergeometry",
            "torusgeometry",
            "planegeometry",
            "conegeometry",
        )
        if name in lowered
    }
    object_hits = {
        "group": bool(re.search(r"\bnew\s+(?:THREE\.)?Group\s*\(", code)),
        "lighting": bool(re.search(r"\w+Light\s*\(", code)),
        "controls": "orbitcontrols" in lowered or "camera rig" in lowered,
    }
    object_points = (
        10 * int(object_hits["group"])
        + min(10, len(primitives) * 4)
        + 5 * int(object_hits["lighting"])
        + 5 * int(object_hits["controls"])
    )
    picking_hits = {
        "raycaster": "raycaster" in lowered,
        "intersection": "intersectobjects" in lowered,
        "pointer_event": any(
            event in lowered
            for event in ("pointermove", "pointerdown", "mousemove", "click")
        ),
        "picked_feedback": any(
            token in lowered for token in ("emissive", "highlight", "selected", "hover")
        ),
    }
    choreography_hits = {
        "timeline": bool(re.search(r"\bgsap\.timeline\s*\(", code)),
        "camera_transition": bool(
            re.search(r"\b(?:gsap|timeline|tl)\.to\(\s*camera", lowered)
        ),
        "mesh_transition": bool(
            re.search(r"\b(?:gsap|timeline|tl)\.to\(\s*(?:group|mesh|object|product)", lowered)
        ),
    }
    cleanup_hits = {
        "dispose": "dispose(" in lowered,
        "cancel_animation": "cancelanimationframe" in lowered,
        "teardown": "kill(" in lowered or "removeeventlistener" in lowered,
    }
    score = (
        depth_points
        + object_points
        + 5 * sum(picking_hits.values())
        + 10 * int(choreography_hits["timeline"])
        + 5 * int(choreography_hits["camera_transition"])
        + 5 * int(choreography_hits["mesh_transition"])
        + 5 * sum(cleanup_hits.values())
    )
    breakdown.update(
        {
            "non_empty_lines": len(non_empty_lines),
            "distinct_primitives": sorted(primitives),
            "object_hits": object_hits,
            "picking_hits": picking_hits,
            "choreography_hits": choreography_hits,
            "cleanup_hits": cleanup_hits,
        }
    )
    return _scored(score, breakdown)


def _evaluate_blender_mcp(
    _task: BenchmarkTask,
    output: str,
    trace: list[dict[str, Any]],
    environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    """Score Blender tool coverage, live scene mutation, and grounded summary."""
    called = {name: bool(_calls(trace, name)) for name in BLENDER_MCP_TOOLS}
    tool_points = 5 * sum(called.values())

    state = environment.scene_state() if isinstance(environment, BlenderMcpEnv) else {}
    objects = state.get("objects", {}) if isinstance(state, dict) else {}
    created = [name for name in objects if name != "Cube"]
    material_bound = any(objects[name].get("material") for name in created)
    camera_updated = state.get("camera_target") not in (None, "Cube")
    keyframes_recorded = any(obj.get("keyframes") for obj in objects.values())
    rendered = any(
        isinstance(item, dict) and item.get("status") == "rendered"
        for item in (state.get("renders") or [])
    )
    state_points = (
        min(12, len(created) * 6)
        + 10 * int(material_bound)
        + 8 * int(camera_updated)
        + 8 * int(keyframes_recorded)
        + 7 * int(rendered)
    )

    summary_terms = ("render", "camera", "material", "keyframe")
    term_hits = {term: term in output.lower() for term in summary_terms}
    grounding = _grounding_ratio(output, trace, environment)
    summary_points = 3 * sum(term_hits.values()) + 13 * grounding

    breakdown = {
        "required_tools": called,
        "tool_points": tool_points,
        "created_objects": sorted(created),
        "material_bound": material_bound,
        "camera_target_updated": camera_updated,
        "keyframes_recorded": keyframes_recorded,
        "render_recorded": rendered,
        "state_points": state_points,
        "summary_terms": term_hits,
        "grounding_ratio": round(grounding, 3),
        "summary_points": round(summary_points, 2),
    }
    return _scored(tool_points + state_points + summary_points, breakdown)


def _parse_decision_answers(output: str) -> dict[str, Any] | None:
    """Decode an answers object or flat question map, including fenced JSON."""
    text = (output or "").strip()
    candidates = [text] if text else []
    candidates.extend(
        match.group(1) for match in _DECISION_JSON_BLOCK.finditer(text)
    )
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, Mapping):
            continue
        answers = payload.get("answers")
        if isinstance(answers, Mapping):
            return dict(answers)
        return dict(payload)
    return None


def _decision_accuracy(
    question_type: str, value: Any, expected: Any, spec: Mapping[str, Any]
) -> float:
    """Return 0.0-1.0 decision accuracy for one System 1 question."""
    if question_type == "noul":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        probability = float(value)
        if not 0.0 <= probability <= 1.0:
            return 0.0
        if bool(expected):
            if probability >= 0.7:
                return 1.0
            return 0.5 if probability > 0.5 else 0.0
        if probability <= 0.3:
            return 1.0
        return 0.5 if probability < 0.5 else 0.0
    if question_type == "choice":
        return 1.0 if isinstance(value, str) and value == expected else 0.0
    if question_type == "score":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return 0.0
        criteria = spec.get("criteria")
        levels = len(criteria) if isinstance(criteria, (list, tuple)) else 0
        score = float(value)
        if levels > 1 and not 0.0 <= score <= levels - 1:
            return 0.0
        target = float(expected)
        if abs(score - target) <= 0.5:
            return 1.0
        span = float(levels - 1) if levels > 1 else 1.0
        return max(0.0, 1.0 - abs(score - target) / span)
    return 0.0


def _decision_schema_valid(
    question_type: str, value: Any, expected: Any, spec: Mapping[str, Any]
) -> bool:
    """Whether one answer is well-formed and correctly calibrated."""
    if question_type == "noul":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        probability = float(value)
        return 0.0 <= probability <= 1.0 and (probability >= 0.5) == bool(expected)
    if question_type == "choice":
        if not isinstance(value, str) or not value:
            return False
        criteria = spec.get("criteria")
        return not isinstance(criteria, Mapping) or value in criteria
    if question_type == "score":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return False
        criteria = spec.get("criteria")
        levels = len(criteria) if isinstance(criteria, (list, tuple)) else 0
        score = float(value)
        return levels <= 1 or 0.0 <= score <= levels - 1
    return False


def _evaluate_system1_decisions(
    task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    """Score System 1 decisions by accuracy (75) plus schema calibration (25)."""
    payload = task.system1_payload or {}
    questions = payload.get("questions")
    expected = payload.get("expected")
    if not isinstance(questions, Mapping) or not isinstance(expected, Mapping):
        return 0.0, 100.0, {"reason": "task has no decision payload"}
    answers = _parse_decision_answers(output)
    breakdown: dict[str, Any] = {
        "parsed": answers is not None,
        "answer_count": len(answers) if isinstance(answers, Mapping) else 0,
        "question_count": len(questions),
        "questions": {},
    }
    if answers is None or not questions:
        return 0.0, 100.0, breakdown

    accuracy_weight = 75.0 / len(questions)
    schema_weight = 25.0 / len(questions)
    accuracy_points = 0.0
    schema_points = 0.0
    correct = 0
    partial = 0
    value_keys = {"noul": "noul", "choice": "choice", "score": "score"}
    for question_id, raw_spec in questions.items():
        spec = raw_spec if isinstance(raw_spec, Mapping) else {}
        question_type = str(spec.get("type") or "")
        raw_answer = answers.get(question_id)
        value_key = value_keys.get(question_type, "")
        # A flat answer map uses the question type's value directly.
        answer = (
            raw_answer
            if isinstance(raw_answer, Mapping)
            else {value_key: raw_answer, "type": question_type}
        )
        value = answer.get(value_key)
        type_ok = not bool(answer.get("type")) or answer.get("type") == question_type
        target = expected.get(question_id)
        accuracy = (
            _decision_accuracy(question_type, value, target, spec) if type_ok else 0.0
        )
        valid = (
            type_ok
            and bool(value_key)
            and _decision_schema_valid(question_type, value, target, spec)
        )
        accuracy_points += accuracy_weight * accuracy
        schema_points += schema_weight * (1.0 if valid else 0.0)
        if accuracy == 1.0:
            correct += 1
        elif accuracy > 0.0:
            partial += 1
        breakdown["questions"][question_id] = {
            "type": question_type,
            "expected": target,
            "got": value,
            "accuracy": round(accuracy, 3),
            "valid_schema": valid,
        }
    breakdown.update(
        {
            "correct": correct,
            "partial": partial,
            "accuracy_points": round(accuracy_points, 2),
            "schema_points": round(schema_points, 2),
        }
    )
    return round(accuracy_points + schema_points, 2), 100.0, breakdown


def _evaluate_generic(
    _task: BenchmarkTask,
    output: str,
    _trace: list[dict[str, Any]],
    _environment: ToolEnvironment | None,
) -> tuple[float, float, dict[str, Any]]:
    """Fallback scorer so new tasks still receive deterministic, bounded feedback."""
    words = len(re.findall(r"\b[\w'-]+\b", output))
    score = min(100.0, words / 5.0)
    return score, 100.0, {"word_count": words, "generic": True}
