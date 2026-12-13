"""Tests for the System 1 decision benchmark suite and its chat fallback."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from contextlib import asynccontextmanager
from typing import Any

import pytest

from app.benchmarks import advisor, evaluator, exporter
from app.benchmarks import runner as runner_module
from app.benchmarks.runner import BenchmarkRunner
from app.benchmarks.suites import SUITES, get_task, select_tasks
from app.config import Settings
from app.db import Database
from app.schemas import DiscoveredModel, LifecycleStatus
from app.services import inference as inference_module
from app.services.inference import InferenceClient, InferenceResult

TEV1_STATE = "Support ticket INV-8841 may contain a duplicate charge."
TEV1_QUESTIONS = {
    "q1": {"type": "noul", "instructions": "Is the user asking for a refund?"},
    "q2": {
        "type": "choice",
        "instructions": "Which team should handle this?",
        "criteria": {"billing": "Billing and refunds", "tech": "Technical support"},
    },
    "q3": {
        "type": "score",
        "instructions": "How urgent is this?",
        "criteria": ["Routine", "Soon", "Immediate"],
    },
}
TEV1_RESPONSE = {
    "model": "tev1:0.8b",
    "answers": {
        "q1": {"type": "noul", "noul": 0.999},
        "q2": {
            "type": "choice",
            "choice": "billing",
            "probabilities": {"billing": 0.999, "tech": 0.001},
            "confidence": 0.998,
        },
        "q3": {
            "type": "score",
            "score": 1.288,
            "legend": {"0": "Routine", "1": "Soon", "2": "Immediate"},
            "probabilities": {"0": 0.145, "1": 0.420, "2": 0.435},
            "confidence": 0.0,
        },
    },
    "usage": {"input_tokens": 364, "output_tokens": 0},
}

SYSTEM1_TASK_IDS = {
    "s1_noul_policy_triage",
    "s1_choice_intent_routing",
    "s1_score_severity_grading",
}


def _model(
    model_id: str, *, capabilities: list[str] | None = None
) -> DiscoveredModel:
    provider, model_key = model_id.split(":", 1)
    return DiscoveredModel(
        id=model_id,
        provider=provider,  # type: ignore[arg-type]
        model_key=model_key,
        display_name=model_key,
        model_type="llm",
        capabilities=capabilities or [],
    )


class _FakeNativeClient:
    """AsyncClient stub that records native posts and returns the System 1 answers."""

    instances: list["_FakeNativeClient"] = []

    def __init__(self, **_kwargs: Any) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        _FakeNativeClient.instances.append(self)

    async def __aenter__(self) -> "_FakeNativeClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def post(self, path: str, json: dict[str, Any]) -> Any:
        self.calls.append((path, json))

        class _Response:
            status_code = 200

            def json(self) -> dict[str, Any]:
                return TEV1_RESPONSE

        return _Response()


def _stub_native_endpoint(monkeypatch: Any) -> type[_FakeNativeClient]:
    _FakeNativeClient.instances = []
    monkeypatch.setattr(inference_module.httpx, "AsyncClient", _FakeNativeClient)
    return _FakeNativeClient


# --- Inference: native System 1 endpoint -----------------------------------


@pytest.mark.asyncio
async def test_system_one_uses_native_ollama_endpoint_with_exact_payload(
    monkeypatch: Any,
) -> None:
    class FakeResponse:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return TEV1_RESPONSE

    class FakeClient:
        instances: list["FakeClient"] = []

        def __init__(self, **kwargs: Any) -> None:
            self.base_url = kwargs.get("base_url")
            self.calls: list[tuple[str, dict[str, Any]]] = []
            FakeClient.instances.append(self)

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def post(
            self, path: str, json: dict[str, Any]
        ) -> FakeResponse:
            self.calls.append((path, json))
            return FakeResponse()

    monkeypatch.setattr(inference_module.httpx, "AsyncClient", FakeClient)
    FakeClient.instances = []
    config = Settings(ollama_base_url="http://localhost:11434")
    client = InferenceClient(config=config)

    result = await client.system_one(
        _model("ollama:tev1:0.8b", capabilities=["decision"]),
        TEV1_STATE,
        TEV1_QUESTIONS,
    )

    assert len(FakeClient.instances) == 1
    assert FakeClient.instances[0].base_url == "http://localhost:11434"
    assert FakeClient.instances[0].calls == [
        (
            "/v1/systemone",
            {"model": "tev1:0.8b", "state": TEV1_STATE, "questions": TEV1_QUESTIONS},
        )
    ]
    assert json.loads(result.text) == TEV1_RESPONSE["answers"]
    assert result.prompt_tokens == 364
    assert result.completion_tokens == 0
    assert result.total_tokens == 364
    assert result.tokens_per_sec == 0.0
    assert result.duration_ms > 0
    assert result.ttft_ms == result.duration_ms


@pytest.mark.asyncio
async def test_system_one_native_rejects_http_errors(monkeypatch: Any) -> None:
    class FakeResponse:
        status_code = 500

    class FakeClient:
        def __init__(self, **_kwargs: Any) -> None:
            return None

        async def __aenter__(self) -> "FakeClient":
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def post(self, _path: str, json: dict[str, Any]) -> FakeResponse:
            return FakeResponse()

    monkeypatch.setattr(inference_module.httpx, "AsyncClient", FakeClient)
    with pytest.raises(RuntimeError, match="System 1 request failed with 500"):
        await InferenceClient().system_one(
            _model("ollama:tev1:latest", capabilities=["decision"]),
            TEV1_STATE,
            TEV1_QUESTIONS,
        )


@pytest.mark.asyncio
async def test_system_one_routes_arbitrary_ollama_decision_model_natively(
    monkeypatch: Any,
) -> None:
    fake_client = _stub_native_endpoint(monkeypatch)
    model = _model("ollama:custom-decision:1b", capabilities=["decision"])

    result = await InferenceClient().system_one(model, TEV1_STATE, TEV1_QUESTIONS)

    assert len(fake_client.instances) == 1
    assert fake_client.instances[0].calls == [
        (
            "/v1/systemone",
            {
                "model": "custom-decision:1b",
                "state": TEV1_STATE,
                "questions": TEV1_QUESTIONS,
            },
        )
    ]
    assert json.loads(result.text) == TEV1_RESPONSE["answers"]


# --- Inference: System 2 structured JSON fallback ---------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["ollama", "lmstudio"])
async def test_system_one_falls_back_to_structured_json_chat(
    monkeypatch: Any, provider: str
) -> None:
    model = _model(f"{provider}:generative-model", capabilities=["completion"])
    client = InferenceClient()
    captured: dict[str, Any] = {}
    fallback_text = "```json\n" + json.dumps(
        {
            "q1": {"type": "noul", "noul": 0.99},
            "q2": {"type": "choice", "choice": "billing"},
            "q3": {"type": "score", "score": 2.0},
        }
    ) + "\n```"

    async def fake_stream(
        _model: DiscoveredModel,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **kwargs: Any,
    ) -> InferenceResult:
        captured["messages"] = messages
        captured["tools"] = tools
        captured["kwargs"] = kwargs
        return InferenceResult(
            text=fallback_text,
            ttft_ms=12.0,
            duration_ms=80.0,
            prompt_tokens=40,
            completion_tokens=20,
            total_tokens=60,
            tokens_per_sec=250.0,
        )

    monkeypatch.setattr(client, "stream", fake_stream)
    result = await client.system_one(model, TEV1_STATE, TEV1_QUESTIONS, timeout_sec=45.0)

    assert result.text == fallback_text
    assert captured["tools"] is None
    assert captured["kwargs"] == {"timeout_sec": 45.0}
    messages = captured["messages"]
    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert '"type": "noul"' in messages[0]["content"]
    assert '"type": "choice"' in messages[0]["content"]
    assert '"type": "score"' in messages[0]["content"]
    assert "single JSON object" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert TEV1_STATE in messages[1]["content"]
    assert TEV1_QUESTIONS == json.loads(
        messages[1]["content"].split("QUESTIONS:\n", 1)[1].split("\n\nReturn", 1)[0]
    )


@pytest.mark.asyncio
async def test_system_one_chat_400_falls_back_to_native_for_undiscovered_model(
    monkeypatch: Any,
) -> None:
    fake_client = _stub_native_endpoint(monkeypatch)
    model = _model("ollama:custom-decision:1b")  # /api/show omitted "decision"
    client = InferenceClient()

    async def rejected_chat(
        _model: DiscoveredModel,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **_kwargs: Any,
    ) -> InferenceResult:
        import httpx

        request = httpx.Request("POST", "http://localhost:11434/api/chat")
        response = httpx.Response(
            400,
            json={"error": "custom-decision:1b does not support chat"},
            request=request,
        )
        raise httpx.HTTPStatusError(
            "Chat rejected", request=request, response=response
        )

    monkeypatch.setattr(client, "stream", rejected_chat)

    result = await client.system_one(model, TEV1_STATE, TEV1_QUESTIONS)

    assert len(fake_client.instances) == 1
    assert fake_client.instances[0].calls == [
        (
            "/v1/systemone",
            {
                "model": "custom-decision:1b",
                "state": TEV1_STATE,
                "questions": TEV1_QUESTIONS,
            },
        )
    ]
    assert json.loads(result.text) == TEV1_RESPONSE["answers"]


@pytest.mark.asyncio
async def test_system_one_chat_non_400_error_does_not_fall_back(
    monkeypatch: Any,
) -> None:
    model = _model("ollama:custom-decision:1b")
    client = InferenceClient()
    native_calls: list[str] = []

    async def failing_chat(
        _model: DiscoveredModel,
        state: str,
        questions: dict[str, dict[str, Any]],
        timeout_sec: float,
    ) -> InferenceResult:
        raise RuntimeError("Inference request failed with 500: does not support chat")

    async def native(
        model: DiscoveredModel,
        state: str,
        questions: dict[str, dict[str, Any]],
        timeout_sec: float,
    ) -> InferenceResult:
        native_calls.append(model.id)
        return InferenceResult(text="{}")

    monkeypatch.setattr(client, "_system_one_chat", failing_chat)
    monkeypatch.setattr(client, "_system_one_native", native)

    with pytest.raises(RuntimeError, match="500"):
        await client.system_one(model, TEV1_STATE, TEV1_QUESTIONS)

    assert native_calls == []


# --- Evaluator --------------------------------------------------------------


def _correct_output(task_id: str) -> str:
    task = get_task(task_id)
    assert task is not None and task.system1_payload is not None
    payload = task.system1_payload
    expected = payload["expected"]
    answers: dict[str, Any] = {}
    for question_id, spec in payload["questions"].items():
        decision_type = spec["type"]
        if decision_type == "noul":
            answers[question_id] = {
                "type": "noul",
                "noul": 0.99 if expected[question_id] else 0.01,
            }
        elif decision_type == "choice":
            answers[question_id] = {
                "type": "choice",
                "choice": expected[question_id],
            }
        else:
            answers[question_id] = {
                "type": "score",
                "score": float(expected[question_id]),
            }
    return json.dumps({"answers": answers})


def _wrong_output(task_id: str) -> str:
    task = get_task(task_id)
    assert task is not None and task.system1_payload is not None
    payload = task.system1_payload
    expected = payload["expected"]
    answers: dict[str, Any] = {}
    for question_id, spec in payload["questions"].items():
        decision_type = spec["type"]
        if decision_type == "noul":
            answers[question_id] = {
                "type": "noul",
                "noul": 0.01 if expected[question_id] else 0.99,
            }
        elif decision_type == "choice":
            wrong = next(
                key for key in spec["criteria"] if key != expected[question_id]
            )
            answers[question_id] = {"type": "choice", "choice": wrong}
        else:
            answers[question_id] = {"type": "score", "score": 0.0}
    return json.dumps({"answers": answers})


@pytest.mark.parametrize("task_id", sorted(SYSTEM1_TASK_IDS))
def test_evaluator_rewards_correct_system1_decisions(task_id: str) -> None:
    task = get_task(task_id)
    assert task is not None
    result = evaluator.evaluate(task, _correct_output(task_id))
    assert result.score == 100.0
    assert result.passed is True
    assert result.breakdown["parsed"] is True
    assert result.breakdown["correct"] == len(task.system1_payload["questions"])
    assert all(
        entry["valid_schema"]
        for entry in result.breakdown["questions"].values()
    )


@pytest.mark.parametrize("task_id", sorted(SYSTEM1_TASK_IDS))
def test_evaluator_rejects_wrong_and_malformed_decisions(task_id: str) -> None:
    task = get_task(task_id)
    assert task is not None
    wrong = evaluator.evaluate(task, _wrong_output(task_id))
    assert wrong.passed is False
    assert wrong.score < 60.0
    assert wrong.breakdown["correct"] == 0

    malformed = evaluator.evaluate(task, "I cannot produce a decision.")
    assert malformed.score == 0.0
    assert malformed.passed is False
    assert malformed.breakdown["parsed"] is False


def test_evaluator_accepts_flat_fenced_json_and_partial_credit() -> None:
    noul_task = get_task("s1_noul_policy_triage")
    assert noul_task is not None and noul_task.system1_payload is not None
    answers = json.loads(_correct_output(noul_task.id))["answers"]
    for question_id, answer in answers.items():
        if answer["noul"] > 0.5:
            answers[question_id] = {"type": "noul", "noul": 0.6}
    fenced = "```json\n" + json.dumps(answers) + "\n```"
    partial = evaluator.evaluate(noul_task, fenced)
    assert partial.breakdown["parsed"] is True
    assert partial.breakdown["answer_count"] == 4
    assert partial.breakdown["partial"] == 3
    assert partial.breakdown["correct"] == 1
    assert 0.0 < partial.score < 100.0

    score_task = get_task("s1_score_severity_grading")
    assert score_task is not None
    wrong_type = evaluator.evaluate(
        score_task,
        json.dumps(
            {
                "outage_severity": {"type": "choice", "choice": "billing"},
                "revenue_impact": {"type": "score", "score": 3.0},
            }
        ),
    )
    assert wrong_type.breakdown["questions"]["outage_severity"]["accuracy"] == 0.0
    assert wrong_type.breakdown["questions"]["outage_severity"]["valid_schema"] is False
    assert wrong_type.score < 60.0


# --- Runner -----------------------------------------------------------------


class _RecordingLifecycle:
    async def load_model(self, provider: str, model_key: str) -> float:
        return 5.0

    async def unload_all(self) -> None:
        return None

    async def get_loaded_models(self) -> LifecycleStatus:
        return LifecycleStatus(clean=True)


class _FakeSampler:
    def __init__(self, **_kwargs: Any) -> None:
        return None

    def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    def summary(self) -> dict[str, float]:
        return {
            "peak_vram_mb": 100.0,
            "peak_ram_mb": 200.0,
            "avg_cpu_percent": 10.0,
            "avg_gpu_util_percent": 20.0,
        }


class _RecordingInference:
    def __init__(self, calls: list[Any]) -> None:
        self.calls = calls

    async def stream(
        self,
        model: DiscoveredModel,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        **_kwargs: Any,
    ) -> InferenceResult:
        self.calls.append(("stream", model.id))
        return InferenceResult(
            text="generative answer",
            duration_ms=10.0,
            ttft_ms=5.0,
            prompt_tokens=1,
            completion_tokens=1,
            total_tokens=2,
        )

    async def system_one(
        self,
        model: DiscoveredModel,
        state: str,
        questions: dict[str, Any],
        **_kwargs: Any,
    ) -> InferenceResult:
        self.calls.append(("system_one", model.id))
        return InferenceResult(
            text=json.dumps({"answers": {}}),
            duration_ms=10.0,
            ttft_ms=10.0,
            prompt_tokens=1,
            completion_tokens=0,
            total_tokens=1,
        )


def test_select_tasks_for_model_filters_decision_only_models() -> None:
    runner = BenchmarkRunner()
    all_tasks = select_tasks([])
    decision_only = _model("ollama:tev1:0.8b", capabilities=["decision"])
    hybrid = _model(
        "ollama:tev1-hybrid", capabilities=["decision", "completion"]
    )
    generative = _model("ollama:llama3.1:8b", capabilities=["completion"])

    default = runner._select_tasks_for_model(decision_only, all_tasks, [])
    assert {task.id for task in default} == SYSTEM1_TASK_IDS
    assert all(task.suite_id == "system1_decisions" for task in default)

    assert runner._select_tasks_for_model(generative, all_tasks, []) == all_tasks
    assert runner._select_tasks_for_model(hybrid, all_tasks, []) == all_tasks
    coding_tasks = select_tasks(["coding_engineering"])
    assert runner._select_tasks_for_model(decision_only, coding_tasks, []) == coding_tasks
    assert (
        runner._select_tasks_for_model(decision_only, coding_tasks, ["coding_engineering"])
        == coding_tasks
    )


@pytest.mark.asyncio
async def test_runner_full_run_uses_system1_only_for_decision_only_model(
    tmp_path: Any, monkeypatch: Any
) -> None:
    database = Database(tmp_path / "system1-run.db")
    await database.init_db()
    decision_only = _model("ollama:tev1:0.8b", capabilities=["decision"])
    generative = _model("ollama:llama3.1:8b", capabilities=["completion"])
    calls: list[Any] = []

    async def fake_discover() -> tuple[list[DiscoveredModel], dict[str, Any]]:
        return [decision_only, generative], {}

    monkeypatch.setattr(runner_module, "HardwareSampler", _FakeSampler)
    runner = BenchmarkRunner(
        database=database,
        inference=_RecordingInference(calls),
        lifecycle=_RecordingLifecycle(),
        discover=fake_discover,
    )
    created = await runner.start_run(mode="full")
    row: dict[str, Any] | None = None
    for _ in range(500):
        row = await runner.get_run(created["id"])
        if row is not None and row["status"] != "running":
            break
        await asyncio.sleep(0.01)
    assert row is not None and row["status"] == "completed"

    results = await runner.get_task_results(created["id"])
    decision_results = [r for r in results if r["model_id"] == decision_only.id]
    generative_results = [r for r in results if r["model_id"] == generative.id]
    assert {r["task_id"] for r in decision_results} == SYSTEM1_TASK_IDS
    assert {r["task_id"] for r in generative_results} == {
        task.id for task in select_tasks([])
    }
    assert ("system_one", decision_only.id) in calls
    assert not any(
        call[0] == "stream" and call[1] == decision_only.id for call in calls
    )
    summary = json.loads(row["summary_json"])
    assert summary["tasks_total"] == 3 + len(select_tasks([]))
    assert summary["models_completed"] == 2


# --- Advisor and exporter ---------------------------------------------------


def _result_row(model_id: str, category: str, score: float) -> dict[str, Any]:
    return {
        "run_id": "run-system1",
        "model_id": model_id,
        "provider": model_id.split(":", 1)[0],
        "model_key": model_id.split(":", 1)[1],
        "suite_id": "system1_decisions",
        "task_id": f"task-{category}",
        "task_title": category,
        "category": category,
        "status": "completed",
        "score": score,
        "max_score": 100.0,
        "passed": int(score >= 60.0),
        "load_time_ms": 10.0,
        "ttft_ms": 5.0,
        "duration_ms": 20.0,
        "prompt_tokens": 10,
        "completion_tokens": 0,
        "total_tokens": 10,
        "tokens_per_sec": 0.0,
        "peak_ram_mb": 100.0,
        "peak_vram_mb": 200.0,
        "avg_cpu_percent": 10.0,
        "avg_gpu_util_percent": 20.0,
        "raw_output": "{}",
        "tool_trace_json": "[]",
        "score_breakdown_json": "{}",
        "error": None,
    }


def test_advisor_and_exporter_include_system1_decision_winner() -> None:
    rows = [
        _result_row(model_id, category, score)
        for model_id, score in (("ollama:tev1:0.8b", 95.0), ("ollama:weak", 40.0))
        for category in ("system1_noul", "system1_choice", "system1_score")
    ]
    report = advisor.build_report(rows)
    assert (
        report["winners"]["best_system1_decisions"]["model_id"]
        == "ollama:tev1:0.8b"
    )
    assert "best_system1_decisions" in advisor.CATEGORY_GROUPS
    assert "best_system1_decisions" in exporter.WINNER_TAGS
    assert advisor.winner_for(
        report, "best_system1_decisions", "ollama:tev1:0.8b"
    )
    for category in ("system1_noul", "system1_choice", "system1_score", "system1_decisions"):
        assert advisor.CATEGORY_LABELS[category]

    csv_text = exporter.export_leaderboard_csv(report)
    csv_rows = list(csv.reader(io.StringIO(csv_text)))
    tag_index = csv_rows[0].index("winner_tags")
    tags_by_model = {row[0]: row[tag_index] for row in csv_rows[1:]}
    assert "best_system1_decisions" in tags_by_model["ollama:tev1:0.8b"]
    assert "best_system1_decisions" not in tags_by_model["ollama:weak"]


def test_suite_contains_exact_system1_tasks_and_payloads() -> None:
    suite = next(suite for suite in SUITES if suite.id == "system1_decisions")
    assert suite.title == "System 1 Decision Models (Noul, Choice & Score)"
    assert [task.id for task in suite.tasks] == [
        "s1_noul_policy_triage",
        "s1_choice_intent_routing",
        "s1_score_severity_grading",
    ]
    for task in suite.tasks:
        assert task.system1_payload is not None
        assert task.system1_payload["state"]
        assert task.system1_payload["questions"]
        assert set(task.system1_payload["expected"]) == set(
            task.system1_payload["questions"]
        )


@pytest.mark.asyncio
async def test_lifecycle_loads_decision_model_via_systemone_fallback(
    monkeypatch: Any,
) -> None:
    import httpx
    from app.services.lifecycle import ModelLifecycleManager

    manager = ModelLifecycleManager()
    calls: list[tuple[str, str, Any]] = []

    async def fake_unload_all() -> None:
        return None

    async def fake_loaded_keys() -> set[str]:
        return {"tev1:0.8b"}

    async def fake_request(
        method: str, path: str, payload: dict[str, Any] | None = None, **_kwargs: Any
    ) -> Any:
        calls.append((method, path, payload))
        if path == "/api/generate":
            req = httpx.Request("POST", "http://localhost:11434/api/generate")
            resp = httpx.Response(
                400, json={"error": '"tev1:0.8b" does not support generate'}, request=req
            )
            raise httpx.HTTPStatusError("400", request=req, response=resp)
        return {"answers": {"ready": {"type": "noul", "noul": 0.99}}}

    monkeypatch.setattr(manager, "_unload_all_locked", fake_unload_all)
    monkeypatch.setattr(manager, "_ollama_loaded_keys", fake_loaded_keys)
    monkeypatch.setattr(manager, "_request", fake_request)

    elapsed = await manager.load_model("ollama", "tev1:0.8b", timeout_sec=5.0)
    assert elapsed >= 0
    assert [path for _m, path, _p in calls] == ["/api/generate", "/v1/systemone"]
