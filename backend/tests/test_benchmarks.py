"""Tests for the benchmark sandbox, evaluator, runner, advisor, and API."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.api import routes
from app.benchmarks import advisor, evaluator, exporter
from app.benchmarks import runner as runner_module
from app.benchmarks.mcp_tools import MultiToolEnv, SiteAnalyticsMcpEnv
from app.benchmarks.runner import BenchmarkRunner, RunConflictError
from app.benchmarks.suites import BUGGY_RATE_LIMITER, SUITES, get_task, select_tasks
from app.db import Database
from app.schemas import DiscoveredModel, LifecycleStatus
from app.services import inference as inference_module
from app.services.inference import InferenceClient, InferenceResult

CORRECT_LIMITER = '''from __future__ import annotations


class SlidingWindowRateLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        if limit <= 0:
            raise ValueError("limit must be positive")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, list[float]] = {}

    def _prune(self, key: str, now: float) -> list[float]:
        cutoff = now - self.window_seconds
        events = [timestamp for timestamp in self._events.get(key, []) if timestamp > cutoff]
        self._events[key] = events
        return events

    def allow(self, key: str, now: float) -> bool:
        events = self._prune(key, now)
        if len(events) >= self.limit:
            return False
        events.append(now)
        return True

    def retry_after(self, key: str, now: float) -> float:
        events = self._prune(key, now)
        if len(events) < self.limit:
            return 0.0
        return max(0.0, self.window_seconds - (now - min(events)))
'''


def _model(model_id: str, *, display_name: str | None = None) -> DiscoveredModel:
    provider, key = model_id.split(":", 1)
    return DiscoveredModel(
        id=model_id,
        provider=provider,  # type: ignore[arg-type]
        model_key=key,
        display_name=display_name or key,
        model_type="llm",
    )


def _trace_call(
    tool: str, arguments: dict[str, Any], result: dict[str, Any]
) -> dict[str, Any]:
    return {"turn": 0, "tool": tool, "arguments": arguments, "result": result}


def _result_row(
    *,
    model_id: str,
    task_id: str,
    category: str,
    score: float,
    provider: str = "ollama",
    passed: bool = True,
    tps: float = 20.0,
    ttft: float = 120.0,
    vram: float = 4000.0,
    ram: float = 6000.0,
) -> dict[str, Any]:
    return {
        "run_id": "run-1",
        "model_id": model_id,
        "provider": provider,
        "model_key": model_id.split(":", 1)[1],
        "suite_id": "suite-1",
        "task_id": task_id,
        "task_title": task_id,
        "category": category,
        "status": "completed",
        "score": score,
        "max_score": 100.0,
        "passed": int(passed),
        "load_time_ms": 1200.0,
        "ttft_ms": ttft,
        "duration_ms": 3400.0,
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": 150,
        "tokens_per_sec": tps,
        "peak_ram_mb": ram,
        "peak_vram_mb": vram,
        "avg_cpu_percent": 33.5,
        "avg_gpu_util_percent": 88.0,
        "raw_output": "output",
        "tool_trace_json": "[]",
        "score_breakdown_json": "{}",
        "error": None,
    }


# --- MCP sandboxes ---------------------------------------------------------


@pytest.mark.asyncio
async def test_site_analytics_seo_tools_audit_and_mutate_state() -> None:
    env = SiteAnalyticsMcpEnv()
    assert len(env.tools) == 9
    assert {"seo_get_page_audit", "ga_compare_periods"} <= env.tool_names

    audit = await env.execute("seo_get_page_audit", {"url": "/pricing"})
    assert audit["ok"] is True
    assert audit["h1_count"] == 2
    assert audit["word_count"] == 412
    assert audit["canonical"] is None
    assert "/plan/legacy" in audit["broken_links"]
    assert any("H1" in issue["issue"] for issue in audit["issues"])

    rankings = await env.execute("seo_get_keyword_rankings", {"domain": "example.com"})
    assert rankings["keywords"][0]["keyword"] == "local llm benchmarking"
    vitals = await env.execute("seo_check_core_web_vitals", {"url": "/pricing"})
    assert vitals["mobile"]["lcp_ms"] == 3200
    assert vitals["desktop"]["score"] == 92
    assert vitals["passes_core_web_vitals"]["mobile"] is False
    links = await env.execute("seo_get_internal_links", {"topic": "local llm benchmarking"})
    assert len(links["approved_links"]) >= 3

    title = "Local LLM Benchmarking Pricing | Compare Plans"
    description = (
        "Compare transparent pricing for local LLM benchmarking, including model "
        "runs, tool-call tests, and hardware telemetry on your own machine."
    )
    assert 120 <= len(description) <= 160
    updated = await env.execute(
        "seo_update_meta_tags",
        {"url": "/pricing", "title": title, "meta_description": description},
    )
    assert updated["status"] == "updated"
    state = env.page_state("/pricing")
    assert state is not None and state["title"] == title
    assert state["meta_description"] == description

    rejected = await env.execute(
        "seo_update_meta_tags",
        {"url": "/pricing", "title": "x" * 61, "meta_description": "short"},
    )
    assert rejected["status"] == "rejected"
    assert len(rejected["errors"]) == 2
    assert env.page_state("/pricing")["title"] == title
    assert (await env.execute("unknown_tool", {}))["ok"] is False


@pytest.mark.asyncio
async def test_google_analytics_tools_show_pricing_mobile_regression() -> None:
    env = SiteAnalyticsMcpEnv()
    overview = await env.execute("ga_get_traffic_overview", {"period": "last_30d"})
    assert overview["sessions"] == 48200
    assert overview["conversion_rate"] == 0.0284
    assert overview["deltas_vs_prev_30d"]["sessions"] == 0.84

    landing = await env.execute("ga_get_landing_pages", {"period": "last_30d"})
    mobile_pricing = next(
        page
        for page in landing["pages"]
        if page["path"] == "/pricing" and page["device"] == "mobile"
    )
    assert mobile_pricing["conversions"] == 214
    assert "388" in " ".join(landing["regression_notes"])

    mobile_funnel = await env.execute("ga_get_conversion_funnel", {"device": "mobile"})
    assert [step["step"] for step in mobile_funnel["steps"]] == [
        "landing",
        "pricing",
        "signup",
        "checkout",
    ]
    assert mobile_funnel["largest_drop_off"]["step"] == "checkout"
    conversion = await env.execute("ga_compare_periods", {"metric": "conversion_rate"})
    assert conversion["prev_30d"] == 0.0341
    assert conversion["delta_pct"] == -16.72
    assert conversion["direction"] == "down"


@pytest.mark.asyncio
async def test_multi_tool_sandbox_recovers_from_invalid_table() -> None:
    env = MultiToolEnv()
    assert len(env.tools) == 10
    assert set(env.TABLE_COLUMNS) == {"accounts", "subscriptions", "events"}

    invalid = await env.execute(
        "db_run_readonly_query", {"query": "SELECT * FROM customers"}
    )
    assert invalid["ok"] is False
    assert invalid["schema_hint"]["valid_tables"] == ["accounts", "subscriptions", "events"]
    assert "accounts" in invalid["schema_hint"]["suggestion"]

    valid = await env.execute(
        "db_run_readonly_query", {"query": "SELECT * FROM accounts"}
    )
    assert valid["ok"] is True
    assert valid["rows"][0]["id"] == "ACC-1042"

    customer = await env.execute("crm_lookup_customer", {"customer_id": "ACC-1042"})
    assert customer["company"] == "Northwind Labs"
    invoice = await env.execute("billing_check_invoice", {"invoice_id": "INV-8821"})
    assert invoice["days_overdue"] == 18
    funnel = await env.execute("ga_query_funnel", {"device": "mobile"})
    assert funnel["ok"] is True
    audit = await env.execute("seo_audit_page", {"url": "/pricing"})
    assert audit["ok"] is True

    review = await env.execute(
        "calendar_schedule_review",
        {
            "title": "Churn review",
            "datetime": "2026-12-15T10:00:00Z",
            "attendees": ["success-team@example.com"],
        },
    )
    assert review["status"] == "scheduled"
    alert = await env.execute(
        "slack_post_alert",
        {"channel": "#revenue-alerts", "message": "Northwind Labs is at risk."},
    )
    assert alert["status"] == "posted"
    assert len(env.state["slack_alerts"]) == 1
    webhook = await env.execute(
        "webhook_dispatch",
        {"url": "https://hooks.example.com/alerts", "payload": {"id": "ACC-1042"}},
    )
    assert webhook["status"] == "accepted"


# --- Evaluator -------------------------------------------------------------


def test_evaluator_bug_fix_runs_isolated_python_tests() -> None:
    task = get_task("coding_bug_fix")
    assert task is not None
    good = evaluator.evaluate(
        task, f"```python\n{CORRECT_LIMITER}\n```", [], None
    )
    assert good.passed is True
    assert good.score >= 90
    assert good.breakdown["subprocess_tests"]["passed"] == 5
    assert good.breakdown["public_api"] is True

    buggy = evaluator.evaluate(
        task, f"```python\n{BUGGY_RATE_LIMITER}\n```", [], None
    )
    assert buggy.passed is False
    assert buggy.score < good.score
    assert buggy.breakdown["subprocess_tests"]["passed"] < 5
    assert buggy.breakdown["subprocess_tests"]["details"]["half_open_boundary"] == "fail"

    no_code = evaluator.evaluate(task, "I cannot fix this.", [], None)
    assert no_code.score == 0.0
    assert no_code.breakdown["python_block"] is False


def test_evaluator_seo_article_checks_json_ld_and_internal_links() -> None:
    task = get_task("seo_article_writing")
    assert task is not None
    env = SiteAnalyticsMcpEnv()
    rankings = {
        "ok": True,
        "keywords": list(env.KEYWORDS),
    }
    links = {
        "ok": True,
        "approved_links": [dict(link) for link in env.INTERNAL_LINKS],
    }
    trace = [
        _trace_call("seo_get_keyword_rankings", {"domain": "example.com"}, rankings),
        _trace_call(
            "seo_get_internal_links", {"topic": "local llm benchmarking"}, links
        ),
    ]
    description = (
        "Learn how to benchmark local LLMs on real hardware, compare tool calling, "
        "latency, and memory, and turn the results into a repeatable decision."
    )
    assert 120 <= len(description) <= 160
    faq = {
        "@context": "https://schema.org",
        "@type": "FAQPage",
        "mainEntity": [
            {
                "name": f"Question {index} about local llm benchmarking?",
                "acceptedAnswer": {"text": f"Answer {index} with grounded detail."},
            }
            for index in range(3)
        ],
    }
    body = "\n\n".join(
        [
            "META TITLE: Local LLM Benchmarking: Practical Guide",
            f"META DESCRIPTION: {description}",
            "# Local LLM Benchmarking: A Practical Guide",
            "## Why benchmarking local llm benchmarking matters",
            "## Measuring latency and memory",
            "## Tool calling and quality checks",
            "## Turning results into decisions",
            (
                "Start with the [local LLM benchmarking guide](/blog/local-llm-guide) "
                "and compare options on the "
                "[compare local LLM plans and limits](/pricing) page. The target "
                "keyword has 2400 monthly searches. "
                + " ".join(
                    f"Detailed guidance point {index} explains repeatable measurement "
                    "with careful notes and grounded evidence."
                    for index in range(60)
                )
            ),
            "```application/ld+json\n" + json.dumps(faq) + "\n```",
        ]
    )
    good = evaluator.evaluate(task, body, trace, env)
    assert good.breakdown["valid_faq_schema"] is True
    assert good.breakdown["h2_count"] >= 3
    assert len(good.breakdown["approved_links_used"]) == 2
    assert good.score >= 80

    bad_faq = json.loads(json.dumps(faq))
    bad_faq["@type"] = "Article"
    bad = evaluator.evaluate(
        task,
        body.replace(json.dumps(faq), json.dumps(bad_faq)),
        trace,
        env,
    )
    assert bad.breakdown["valid_faq_schema"] is False
    assert bad.score < good.score


def test_evaluator_tool_grounding_rejects_fabricated_figures() -> None:
    task = get_task("ga_mcp_monitoring")
    assert task is not None
    env = SiteAnalyticsMcpEnv()
    trace = []
    for name, args in (
        ("ga_get_traffic_overview", {"period": "last_30d"}),
        ("ga_get_landing_pages", {"period": "last_30d"}),
        ("ga_get_landing_pages", {"period": "prev_30d"}),
        ("ga_get_conversion_funnel", {"device": "mobile"}),
        ("ga_get_conversion_funnel", {"device": "desktop"}),
        ("ga_compare_periods", {"metric": "conversion_rate"}),
    ):
        result = {
            "ok": True,
            **getattr(env, {
                "ga_get_traffic_overview": "_ga_get_traffic_overview",
                "ga_get_landing_pages": "_ga_get_landing_pages",
                "ga_get_conversion_funnel": "_ga_get_conversion_funnel",
                "ga_compare_periods": "_ga_compare_periods",
            }[name])(args),
        }
        trace.append(_trace_call(name, args, result))

    grounded = (
        "Traffic was steady: sessions 48200 versus 47800, users 36150. "
        "Conversion rate fell from 3.41% to 2.84%, a -16.72% change. "
        "Mobile /pricing sessions 18400, bounce rate 0.527, engagement 42s, "
        "conversions 214 versus 388 in the previous period. "
        "The largest funnel drop-off is checkout at 78.16%. "
    ) + ("Grounded recommendation sentence with measurement details. " * 12)
    fabricated = (
        grounded.replace("48200", "99999")
        .replace("214", "777")
        .replace("78.16", "12.34")
    )
    good = evaluator.evaluate(task, grounded, trace, env)
    bad = evaluator.evaluate(task, fabricated, trace, env)
    assert good.breakdown["grounding_ratio"] > bad.breakdown["grounding_ratio"]
    assert good.score > bad.score
    assert "48200" in good.breakdown["figures_found"]
    assert "99999" not in bad.breakdown["figures_found"]


def test_evaluator_structural_tasks_score_expected_sections() -> None:
    ui_task = get_task("coding_ui_component")
    plan_task = get_task("coding_architecture_plan")
    idea_task = get_task("ideation_growth")
    assert ui_task and plan_task and idea_task

    ui = '''```tsx
import React from "react";
interface ModelComparisonCardProps {
  modelName: string;
  provider: string;
  score: number;
  tokensPerSec: number;
  isSelected: boolean;
  onSelect: (modelName: string) => void;
}
export function ModelComparisonCard(props: ModelComparisonCardProps) {
  const { modelName, provider, score, tokensPerSec, isSelected, onSelect } = props;
  return (
    <section className="rounded-lg bg-slate-900 p-4 md:grid md:grid-cols-2">
      <h2 aria-label="Model name">{modelName}</h2>
      <p aria-describedby="provider-name">{provider}</p>
      <button type="button" aria-pressed={isSelected} onClick={() => onSelect(modelName)}>
        Select
      </button>
      <p>Score: {score}/100</p>
      <p>Tokens per second: {tokensPerSec} tok/s</p>
    </section>
  );
}
```
'''
    ui_eval = evaluator.evaluate(ui_task, ui)
    assert ui_eval.breakdown["tsx_block"] is True
    assert len(ui_eval.breakdown["aria_attributes"]) >= 2
    assert ui_eval.score >= 80

    plan = """
## SQLite schema
CREATE TABLE schedules (id INTEGER PRIMARY KEY, cron TEXT NOT NULL);
## REST endpoints
POST /api/schedules returns 201 and GET /api/schedules returns 200.
## Background worker
A polling loop takes a SQLite lock before running one benchmark sequentially.
## Idempotency
The idempotency key is schedule_id plus scheduled_for.
## Retry policy
Retry after 5s, 25s, and 125s with at most 3 attempts.
## Edge cases
Missed runs after downtime and unreachable webhook endpoints are handled.
```json
{"schedule": "daily", "webhook": "https://example.com/hook"}
```
""" + ("Detailed implementation notes. " * 40)
    plan_eval = evaluator.evaluate(plan_task, plan)
    assert all(plan_eval.breakdown["sections"].values())
    assert plan_eval.score >= 80

    ideas = "\n".join(
        [
            f"{index}. Name: Experiment {index}\n"
            f"   Hypothesis: Changing surface {index} will raise activation by {index * 3}%.\n"
            f"   Implementation scope: adjust the docs and onboarding in {index} engineering days.\n"
            f"   Primary KPI: activation from 20% to {20 + index * 3}%.\n"
            f"   Impact vs effort ranking: rank {index} because of scope {index}."
            for index in range(1, 6)
        ]
    ) + "\n" + (
        "Baseline 2400 weekly users, 48200 sessions, 1200 trials, 3600 events, "
        "and 7200 touches inform every experiment. "
        + "Extra growth reasoning. " * 100
    )
    idea_eval = evaluator.evaluate(idea_task, ideas)
    assert idea_eval.breakdown["experiment_count"] == 5
    assert idea_eval.breakdown["distinct_names"] == 5
    assert idea_eval.score >= 80


# --- Inference -------------------------------------------------------------


@pytest.mark.asyncio
async def test_inference_streams_and_falls_back_to_prompt_tool_calling(
    monkeypatch: Any,
) -> None:
    class FakeResponse:
        def __init__(self, lines: list[str], status_code: int = 200) -> None:
            self.lines = lines
            self.status_code = status_code

        async def aread(self) -> bytes:
            return b"model template does not support tools"

        async def aiter_lines(self) -> AsyncIterator[str]:
            for line in self.lines:
                yield line

    class FakeClient:
        def __init__(self, **_kwargs: Any) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []
            FakeClient.instances.append(self)

        instances: list["FakeClient"] = []

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        @asynccontextmanager
        async def stream(self, method: str, path: str, json: dict[str, Any]) -> AsyncIterator[FakeResponse]:
            self.calls.append((path, json))
            responses = FakeClient.responses
            yield responses.pop(0)

        responses: list[FakeResponse] = []

    monkeypatch.setattr(inference_module.httpx, "AsyncClient", FakeClient)
    FakeClient.instances = []
    FakeClient.responses = [
        FakeResponse([], status_code=422),
        FakeResponse(
            [
                json.dumps({"message": {"content": "Calling tool. "}}),
                json.dumps(
                    {
                        "message": {
                            "content": (
                                '<tool_call>{"name": "seo_get_page_audit", '
                                '"arguments": {"url": "/pricing"}}</tool_call>'
                            )
                        }
                    }
                ),
                json.dumps({"prompt_eval_count": 42, "eval_count": 17, "done": True}),
            ]
        ),
    ]

    client = InferenceClient()
    result = await client.stream(
        _model("ollama:llama3.1:8b"),
        [{"role": "user", "content": "Audit /pricing"}],
        [
            {
                "type": "function",
                "function": {"name": "seo_get_page_audit", "description": "Audit", "parameters": {}},
            }
        ],
    )
    assert result.tool_mode == "prompt_fallback"
    assert result.tool_calls == [
        {"name": "seo_get_page_audit", "arguments": {"url": "/pricing"}}
    ]
    assert result.prompt_tokens == 42
    assert result.completion_tokens == 17
    assert result.total_tokens == 59
    assert result.ttft_ms > 0
    all_calls = [call for instance in FakeClient.instances for call in instance.calls]
    assert len(all_calls) == 2
    retried_payload = all_calls[1][1]
    assert retried_payload.get("tools") is None
    instruction = retried_payload["messages"][0]["content"]
    assert "Native tool calling is unavailable" in instruction
    assert "seo_get_page_audit" in instruction
    assert "Audit" in instruction
    assert retried_payload["messages"][-1] == {
        "role": "user",
        "content": "Audit /pricing",
    }


@pytest.mark.asyncio
async def test_inference_lmstudio_keeps_same_name_tool_calls_distinct(
    monkeypatch: Any,
) -> None:
    class FakeResponse:
        status_code = 200

        def __init__(self, lines: list[str]) -> None:
            self.lines = lines

        async def aiter_lines(self) -> AsyncIterator[str]:
            for line in self.lines:
                yield line

    class FakeClient:
        def __init__(self, **_kwargs: Any) -> None:
            return None

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        @asynccontextmanager
        async def stream(
            self, method: str, path: str, json: dict[str, Any]
        ) -> AsyncIterator[FakeResponse]:
            yield FakeClient.responses.pop(0)

        responses: list[FakeResponse] = []

    def call_chunk(calls: list[dict[str, Any]]) -> str:
        return "data: " + json.dumps({"choices": [{"delta": {"tool_calls": calls}}]})

    monkeypatch.setattr(inference_module.httpx, "AsyncClient", FakeClient)
    FakeClient.responses = [
        FakeResponse(
            [
                call_chunk(
                    [
                        {
                            "index": 0,
                            "function": {
                                "name": "seo_get_page_audit",
                                "arguments": '{"url": "',
                            },
                        }
                    ]
                ),
                call_chunk(
                    [
                        {
                            "index": 1,
                            "function": {
                                "name": "seo_get_page_audit",
                                "arguments": '{"url": "',
                            },
                        }
                    ]
                ),
                call_chunk(
                    [{"index": 0, "function": {"arguments": '/pricing"}'}}]
                ),
                call_chunk([{"index": 1, "function": {"arguments": '/"}'}}]),
                "data: "
                + json.dumps(
                    {
                        "choices": [{"delta": {}}],
                        "usage": {
                            "prompt_tokens": 30,
                            "completion_tokens": 12,
                            "total_tokens": 42,
                        },
                    }
                ),
                "data: [DONE]",
            ]
        )
    ]

    result = await InferenceClient().stream(
        _model("lmstudio:local-model"),
        [{"role": "user", "content": "Audit both pages"}],
        [
            {
                "type": "function",
                "function": {
                    "name": "seo_get_page_audit",
                    "description": "Audit a page",
                    "parameters": {},
                },
            }
        ],
    )
    assert result.tool_calls == [
        {"name": "seo_get_page_audit", "arguments": {"url": "/pricing"}},
        {"name": "seo_get_page_audit", "arguments": {"url": "/"}},
    ]
    assert result.total_tokens == 42


# --- Sequential runner -----------------------------------------------------


async def _wait_for_run(runner: BenchmarkRunner, run_id: str) -> dict[str, Any]:
    for _ in range(500):
        row = await runner.get_run(run_id)
        if row is not None and row["status"] != "running":
            return row
        await asyncio.sleep(0.01)
    raise AssertionError("Run did not finish in time")


class _RecordingLifecycle:
    def __init__(self, calls: list[Any]) -> None:
        self.calls = calls

    async def load_model(self, provider: str, model_key: str) -> float:
        self.calls.append(("load", provider, model_key))
        return 5.0

    async def unload_all(self) -> None:
        self.calls.append(("unload_all",))

    async def get_loaded_models(self) -> LifecycleStatus:
        return LifecycleStatus(clean=True)


class _FakeInference:
    def __init__(self, calls: list[Any]) -> None:
        self.calls = calls

    async def stream(
        self,
        model: DiscoveredModel,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **_kwargs: Any,
    ) -> InferenceResult:
        self.calls.append(("task", model.id))
        has_tool_result = any(message.get("role") == "tool" for message in messages)
        tool_calls = []
        if tools and not has_tool_result:
            tool_calls = [
                {"name": tools[0]["function"]["name"], "arguments": {}}
            ]
        return InferenceResult(
            text="Synthetic grounded answer with 48200 sessions and 214 conversions. "
            * 20,
            tool_calls=tool_calls,
            ttft_ms=10.0,
            duration_ms=100.0,
            prompt_tokens=10,
            completion_tokens=20,
            total_tokens=30,
            tokens_per_sec=200.0,
        )

    async def system_one(
        self,
        model: DiscoveredModel,
        state: str,
        questions: dict[str, Any],
        **_kwargs: Any,
    ) -> InferenceResult:
        self.calls.append(("task", model.id))
        answers: dict[str, Any] = {}
        for question_id, spec in questions.items():
            decision_type = spec["type"]
            if decision_type == "noul":
                answers[question_id] = {"type": "noul", "noul": 0.99}
            elif decision_type == "choice":
                answers[question_id] = {
                    "type": "choice",
                    "choice": next(iter(spec.get("criteria", {}))),
                }
            else:
                answers[question_id] = {"type": "score", "score": 0}
        return InferenceResult(
            text=json.dumps({"answers": answers}),
            ttft_ms=5.0,
            duration_ms=50.0,
            prompt_tokens=10,
            completion_tokens=0,
            total_tokens=10,
            tokens_per_sec=0.0,
        )


class _FakeSampler:
    def __init__(self, **_kwargs: Any) -> None:
        return None

    def start(self) -> None:
        return None

    async def stop(self) -> list[Any]:
        return []

    def summary(self) -> dict[str, float]:
        return {
            "peak_vram_mb": 4200.0,
            "peak_ram_mb": 6100.0,
            "avg_cpu_percent": 30.0,
            "avg_gpu_util_percent": 75.0,
        }


@pytest.mark.asyncio
async def test_runner_enforces_strict_sequential_model_execution(
    tmp_path: Any, monkeypatch: Any
) -> None:
    database = Database(tmp_path / "sequential.db")
    await database.init_db()
    calls: list[Any] = []
    models = [_model("ollama:model-a"), _model("ollama:model-b", display_name="B")]

    async def fake_discover() -> tuple[list[DiscoveredModel], dict[str, Any]]:
        return models, {}

    monkeypatch.setattr(runner_module, "HardwareSampler", _FakeSampler)
    runner = BenchmarkRunner(
        database=database,
        inference=_FakeInference(calls),
        lifecycle=_RecordingLifecycle(calls),
        discover=fake_discover,
    )
    created = await runner.start_run(mode="full")
    run_id = created["id"]
    row = await _wait_for_run(runner, run_id)

    assert row["status"] == "completed"
    loads = [index for index, call in enumerate(calls) if call[0] == "load"]
    unloads = [index for index, call in enumerate(calls) if call[0] == "unload_all"]
    assert len(loads) == 2
    assert len(unloads) == 2
    assert loads[0] < unloads[0] < loads[1] < unloads[1]
    tasks_after_first_load = [
        call
        for call in calls[loads[0] + 1 : unloads[0]]
        if call[0] == "task"
    ]
    tasks_after_second_load = [
        call
        for call in calls[loads[1] + 1 : unloads[1]]
        if call[0] == "task"
    ]
    expected_task_count = len(select_tasks(None, None))
    assert len(tasks_after_first_load) >= expected_task_count
    assert len(tasks_after_second_load) >= expected_task_count
    assert {call[1] for call in tasks_after_first_load} == {"ollama:model-a"}
    assert {call[1] for call in tasks_after_second_load} == {"ollama:model-b"}

    results = await runner.get_task_results(run_id)
    assert len(results) == 2 * expected_task_count
    assert len({result["model_id"] for result in results}) == 2
    assert all(result["peak_vram_mb"] == 4200.0 for result in results)


@pytest.mark.asyncio
async def test_runner_conflict_and_cooperative_cancel_unload(
    tmp_path: Any, monkeypatch: Any
) -> None:
    database = Database(tmp_path / "cancel.db")
    await database.init_db()
    calls: list[Any] = []
    models = [_model("ollama:model-a"), _model("ollama:model-b")]

    async def fake_discover() -> tuple[list[DiscoveredModel], dict[str, Any]]:
        return models, {}

    monkeypatch.setattr(runner_module, "HardwareSampler", _FakeSampler)
    runner = BenchmarkRunner(
        database=database,
        inference=_FakeInference(calls),
        lifecycle=_RecordingLifecycle(calls),
        discover=fake_discover,
    )
    holder: dict[str, str] = {}
    original_run_task = runner._run_task

    async def cancel_on_first_task(*args: Any, **kwargs: Any) -> None:
        runner.cancel_run(holder["run_id"])
        await original_run_task(*args, **kwargs)

    monkeypatch.setattr(runner, "_run_task", cancel_on_first_task)
    created = await runner.start_run(mode="custom", model_ids=["ollama:model-a"])
    holder["run_id"] = created["id"]

    with pytest.raises(RunConflictError):
        await BenchmarkRunner.start_run(runner, mode="full")

    row = await _wait_for_run(runner, created["id"])
    assert row["status"] == "cancelled"
    assert json.loads(row["summary_json"])["models_completed"] == 0
    assert calls[0] == ("load", "ollama", "model-a")
    assert ("unload_all",) in calls
    assert calls[-1] == ("unload_all",)
    events = runner._history[created["id"]]
    assert sum(event.event == "task_started" for event in events) == 1
    assert all(call[1] == "ollama:model-a" for call in calls if call[0] == "task")


# --- Advisor and exporter --------------------------------------------------


def test_advisor_report_and_csv_exports() -> None:
    results = [
        _result_row(
            model_id="ollama:code-model",
            task_id="coding_bug_fix",
            category="coding_bugfix",
            score=92,
            tps=24.0,
            ttft=90.0,
            vram=5200.0,
        ),
        _result_row(
            model_id="ollama:code-model",
            task_id="ideation_growth",
            category="ideation",
            score=85,
            tps=24.0,
            ttft=90.0,
            vram=5200.0,
        ),
        _result_row(
            model_id="lmstudio:seo-model",
            task_id="seo_mcp_audit",
            category="seo_mcp",
            score=95,
            provider="lmstudio",
            tps=18.0,
            ttft=140.0,
            vram=4300.0,
        ),
        _result_row(
            model_id="lmstudio:seo-model",
            task_id="coding_bug_fix",
            category="coding_bugfix",
            score=48,
            passed=False,
            provider="lmstudio",
            tps=18.0,
            ttft=140.0,
            vram=4300.0,
        ),
    ]
    report = advisor.build_report(results)
    assert report["model_count"] == 2
    assert set(report["winners"]) == {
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
    }
    assert report["winners"]["best_coding_bugfix"]["model_id"] == "ollama:code-model"
    assert report["winners"]["lightest_footprint"]["model_id"] == "lmstudio:seo-model"
    profiles = {profile["model_id"]: profile for profile in report["profiles"]}
    assert profiles["ollama:code-model"]["pass_rate"] == 100.0
    assert profiles["lmstudio:seo-model"]["weaknesses"] == ["coding_bugfix"]
    assert "Use" in profiles["ollama:code-model"]["when_to_use"]

    run = {
        "id": "run-1",
        "created_at": "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:10:00Z",
        "status": "completed",
        "mode": "full",
    }
    run_csv = exporter.export_run_csv(run, results, report["profiles"])
    reader = csv.reader(io.StringIO(run_csv))
    rows = list(reader)
    assert len(rows) == len(results) + 1
    assert all(len(row) == len(exporter.RUN_HEADER) for row in rows)
    assert rows[0][0] == "run_id"
    assert "when_to_use" in rows[0]
    assert any("Use" in row[rows[0].index("when_to_use")] for row in rows[1:])

    leader_csv = exporter.export_leaderboard_csv(report)
    leader_rows = list(csv.reader(io.StringIO(leader_csv)))
    assert len(leader_rows) == 3
    assert all(len(row) == len(exporter.LEADERBOARD_HEADER) for row in leader_rows)
    tag_index = leader_rows[0].index("winner_tags")
    tags_by_model = {row[0]: row[tag_index] for row in leader_rows[1:]}
    assert "best_coding_bugfix" in tags_by_model["ollama:code-model"]
    assert "best_seo_analytics_mcp" in tags_by_model["lmstudio:seo-model"]


# --- FastAPI endpoints -----------------------------------------------------


@pytest.fixture
def api_client(monkeypatch: Any) -> Any:
    async def fake_init_db() -> None:
        return None

    monkeypatch.setattr(app_main, "init_db", fake_init_db)
    with TestClient(app_main.app) as client:
        yield client


def test_benchmark_api_endpoints(api_client: TestClient, monkeypatch: Any) -> None:
    results = [
        _result_row(
            model_id="ollama:model-a",
            task_id="coding_bug_fix",
            category="coding_bugfix",
            score=88,
        )
    ]
    run_row = {
        "id": "run-test",
        "created_at": "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:01:00Z",
        "status": "completed",
        "mode": "full",
        "selected_models_json": '["ollama:model-a"]',
        "selected_suites_json": '["coding_engineering"]',
        "summary_json": '{"tasks_total": 1}',
        "error": None,
    }
    created = {
        "id": "run-test",
        "created_at": "2026-01-01T00:00:00Z",
        "finished_at": None,
        "status": "running",
        "mode": "custom",
        "selected_models": ["ollama:model-a"],
        "selected_suites": ["coding_engineering"],
        "summary": None,
        "error": None,
    }
    runner = routes.benchmark_runner

    async def fake_start(
        mode: str,
        model_ids: Any = None,
        suite_ids: Any = None,
        task_ids: Any = None,
    ) -> dict[str, Any]:
        return created

    async def fake_list(limit: int = 100) -> list[dict[str, Any]]:
        return [run_row]

    async def fake_get(run_id: str) -> dict[str, Any] | None:
        return run_row if run_id == "run-test" else None

    async def fake_task_results(run_id: str) -> list[dict[str, Any]]:
        return results

    def fake_cancel(run_id: str) -> bool:
        return False

    async def fake_events(run_id: str) -> AsyncIterator[str]:
        yield "event: task_completed\ndata: {\"task_id\": \"coding_bug_fix\"}\n\n"

    async def fake_leaderboard() -> dict[str, Any]:
        return advisor.build_report(results)

    monkeypatch.setattr(runner, "start_run", fake_start)
    monkeypatch.setattr(runner, "list_runs", fake_list)
    monkeypatch.setattr(runner, "get_run", fake_get)
    monkeypatch.setattr(runner, "get_task_results", fake_task_results)
    monkeypatch.setattr(runner, "cancel_run", fake_cancel)
    monkeypatch.setattr(runner, "event_stream", fake_events)
    monkeypatch.setattr(routes, "_leaderboard", fake_leaderboard)

    suites_response = api_client.get("/api/benchmarks/suites")
    assert suites_response.status_code == 200
    suites_payload = suites_response.json()
    assert suites_payload["total_tasks"] == 14
    assert len(suites_payload["suites"]) == 6

    post_response = api_client.post(
        "/api/benchmarks/runs",
        json={"mode": "custom", "model_ids": ["ollama:model-a"], "suite_ids": ["coding_engineering"]},
    )
    assert post_response.status_code == 201
    assert post_response.json()["id"] == "run-test"

    list_response = api_client.get("/api/benchmarks/runs")
    assert list_response.status_code == 200
    assert list_response.json()[0]["selected_suites"] == ["coding_engineering"]

    detail = api_client.get("/api/benchmarks/runs/run-test")
    assert detail.status_code == 200
    assert detail.json()["task_results"][0]["task_id"] == "coding_bug_fix"
    assert detail.json()["report"]["model_count"] == 1
    assert api_client.get("/api/benchmarks/runs/missing").status_code == 404

    stream = api_client.get("/api/benchmarks/runs/run-test/stream")
    assert stream.status_code == 200
    assert "text/event-stream" in stream.headers["content-type"]
    assert "task_completed" in stream.text

    cancel = api_client.post("/api/benchmarks/runs/run-test/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["cancelled"] is False

    exported = api_client.get("/api/benchmarks/runs/run-test/export.csv")
    assert exported.status_code == 200
    assert "model_id" in exported.text
    assert "when_to_use" in exported.text

    leaderboard = api_client.get("/api/benchmarks/leaderboard")
    assert leaderboard.status_code == 200
    assert "best_multi_tool" in leaderboard.json()["winners"]
    leaderboard_csv = api_client.get("/api/benchmarks/leaderboard/export.csv")
    assert leaderboard_csv.status_code == 200
    assert "winner_tags" in leaderboard_csv.text

    async def conflict_start(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise RunConflictError("already running")

    monkeypatch.setattr(runner, "start_run", conflict_start)
    assert api_client.post("/api/benchmarks/runs", json={"mode": "full"}).status_code == 409


def test_benchmark_run_detail_includes_report(
    api_client: TestClient, monkeypatch: Any
) -> None:
    results = [
        _result_row(
            model_id="ollama:model-a",
            task_id="coding_bug_fix",
            category="coding_bugfix",
            score=91,
        )
    ]
    run_row = {
        "id": "run-report",
        "created_at": "2026-01-01T00:00:00Z",
        "finished_at": "2026-01-01T00:01:00Z",
        "status": "completed",
        "mode": "full",
        "selected_models_json": '["ollama:model-a"]',
        "selected_suites_json": "[]",
        "summary_json": None,
        "error": None,
    }

    async def fake_get(run_id: str) -> dict[str, Any] | None:
        return run_row if run_id == "run-report" else None

    async def fake_task_results(run_id: str) -> list[dict[str, Any]]:
        return results

    monkeypatch.setattr(routes.benchmark_runner, "get_run", fake_get)
    monkeypatch.setattr(routes.benchmark_runner, "get_task_results", fake_task_results)

    response = api_client.get("/api/benchmarks/runs/run-report")
    assert response.status_code == 200
    payload = response.json()
    report = payload["report"]
    assert report is not None
    assert report["model_count"] == 1
    assert report["task_count"] == 1
    assert report["winners"]["best_overall"]["model_id"] == "ollama:model-a"
    assert report["profiles"][0]["model_id"] == "ollama:model-a"


def test_models_endpoint_syncs_loaded_state_from_lifecycle() -> None:
    loaded = LifecycleStatus(
        loaded_ollama=["model-a"],
        loaded_lmstudio=["m-x@fp16"],
        clean=False,
    )
    model = DiscoveredModel(
        id="ollama:model-a",
        provider="ollama",
        model_key="model-a",
        display_name="Model A",
        model_type="llm",
        is_loaded=False,
    )
    assert routes._is_model_loaded(model.model_dump(), loaded) is True
    other = DiscoveredModel(
        id="lmstudio:m-y",
        provider="lmstudio",
        model_key="m-y",
        display_name="Model Y",
        model_type="llm",
    )
    assert routes._is_model_loaded(other.model_dump(), loaded) is False


def test_suite_definitions_are_fixed_and_complete() -> None:
    assert [suite.id for suite in SUITES] == [
        "seo_analytics_mcp",
        "coding_engineering",
        "ideation",
        "multi_tool_orchestration",
        "system1_decisions",
        "scene_3d_blender",
    ]
    tasks = [task for suite in SUITES for task in suite.tasks]
    assert len(tasks) == 14
    assert len({task.id for task in tasks}) == 14
    assert all(task.prompt and task.title for task in tasks)
