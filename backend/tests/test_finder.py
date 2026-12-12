"""Tests for hardware-fit scoring, GGUF discovery, install jobs, and finder routes."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import main as app_main
from app.finder_schemas import (
    FinderInstallJob,
    FinderInstallRequest,
    FinderSearchResult,
    FinderSearchResponse,
    InstalledFitResponse,
    InstalledModelFit,
)
from app.schemas import DiscoveredModel, HardwareSnapshot
from app.services import finder


def _snapshot() -> HardwareSnapshot:
    """A 6 GB VRAM + 16 GB RAM system with everything free."""
    return HardwareSnapshot(
        timestamp="2026-01-02T10:00:00Z",
        cpu_percent=10.0,
        cpu_cores=8,
        ram_total_mb=16384.0,
        ram_used_mb=0.0,
        ram_available_mb=16384.0,
        ram_percent=0.0,
        gpu_available=True,
        gpu_name="Test GPU 6GB",
        vram_total_mb=6144.0,
        vram_used_mb=0.0,
        vram_percent=0.0,
        gpu_util_percent=0.0,
        gpu_temp_c=40.0,
    )


def _model(
    model_id: str,
    provider: str,
    model_key: str,
    size_bytes: int,
    **overrides: Any,
) -> DiscoveredModel:
    payload: dict[str, Any] = {
        "id": model_id,
        "provider": provider,
        "model_key": model_key,
        "display_name": model_key,
        "model_type": "llm",
        "size_bytes": size_bytes,
        "params": "7.6B",
        "quantization": "Q4_K_M",
    }
    payload.update(overrides)
    return DiscoveredModel(**payload)


def test_parse_lms_estimate_real_output() -> None:
    output = """Loading model qwen2.5-7b-instruct
Estimated GPU Memory: 4.11 GiB
Estimated Total Memory: 4.11 GiB
Estimate: This model fits in available memory.
"""
    vram_mb, total_mb, verdict = finder.parse_lms_estimate(output)
    assert vram_mb == pytest.approx(4.11 * 1024, abs=0.01)
    assert total_mb == pytest.approx(4.11 * 1024, abs=0.01)
    assert verdict == "This model fits in available memory."

    vram_mb, total_mb, verdict = finder.parse_lms_estimate(
        "Estimated GPU Memory: 2048 MiB\n"
        "Estimated Total Memory: 8 GB\n"
        "Estimate: partial offload\n"
    )
    assert vram_mb == 2048.0
    assert total_mb == 8000.0
    assert verdict == "partial offload"

    vram_mb, total_mb, verdict = finder.parse_lms_estimate(
        "Estimated Total Memory: 3 GiB\nEstimate: fits\n"
    )
    assert vram_mb == 3072.0
    assert total_mb == 3072.0

    assert finder.parse_lms_estimate("") == (None, None, None)
    assert finder.parse_lms_estimate("no memory data here") == (None, None, None)


def test_compute_hardware_budget_with_and_without_gpu() -> None:
    snapshot = _snapshot()
    snapshot.vram_used_mb = 1024.0
    budget = finder.compute_hardware_budget(snapshot)
    assert budget.vram_total_mb == 6144.0
    assert budget.vram_free_mb == 5120.0
    assert budget.ram_total_mb == 16384.0
    assert budget.ram_available_mb == 16384.0
    assert budget.recommended_max_model_gb == pytest.approx(4.25, abs=0.01)

    cpu_only = _snapshot()
    cpu_only.gpu_available = False
    cpu_only.vram_total_mb = None
    cpu_only.vram_used_mb = None
    cpu_only.ram_available_mb = 8192.0
    cpu_budget = finder.compute_hardware_budget(cpu_only)
    assert cpu_budget.vram_total_mb is None
    assert cpu_budget.vram_free_mb == 0.0
    assert cpu_budget.recommended_max_model_gb == pytest.approx(4.8, abs=0.01)


def test_classify_fit_covers_all_tiers() -> None:
    budget = finder.compute_hardware_budget(_snapshot())

    full_tier, full_label, full_score, full_reason = finder.classify_fit(3000, budget)
    hybrid_tier, hybrid_label, hybrid_score, hybrid_reason = finder.classify_fit(
        10240, budget
    )
    cpu_tier, cpu_label, cpu_score, cpu_reason = finder.classify_fit(22000, budget)
    none_tier, none_label, none_score, none_reason = finder.classify_fit(30000, budget)

    assert (full_tier, hybrid_tier, cpu_tier, none_tier) == (
        "full_gpu",
        "hybrid_gpu_ram",
        "cpu_tight",
        "wont_fit",
    )
    assert "GPU" in full_label and "headroom" in full_label
    assert "hybrid" in hybrid_label.lower()
    assert "CPU" in cpu_label
    assert "exceeds" in none_label
    assert full_score > hybrid_score > cpu_score > none_score
    assert 90.0 <= full_score <= 100.0
    assert 60.0 <= hybrid_score < 90.0
    assert 30.0 <= cpu_score < 60.0
    assert 0.0 <= none_score < 30.0
    for reason in (full_reason, hybrid_reason, cpu_reason, none_reason):
        assert "MB" in reason and len(reason) > 40

    _, _, tool_score, tool_reason = finder.classify_fit(
        3000, budget, prefer_tools=True, tool_capable=False
    )
    assert tool_score == pytest.approx(full_score - 15.0, abs=0.01)
    assert "Tool use is not confirmed" in tool_reason
    _, _, capable_score, capable_reason = finder.classify_fit(
        3000, budget, prefer_tools=True, tool_capable=True
    )
    assert capable_score == full_score
    assert "Tool use" not in capable_reason

    assert finder.classify_fit(0, budget)[0] == "wont_fit"


@pytest.mark.asyncio
async def test_get_installed_model_fit_uses_estimates_and_fallback(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(finder, "_estimate_cache", {})
    snapshot = _snapshot()
    monkeypatch.setattr(finder, "get_hardware_snapshot", lambda: snapshot)

    models = [
        _model("ollama:llama3.1:8b", "ollama", "llama3.1:8b", 4_700_000_000),
        _model(
            "lmstudio:qwen2.5-7b-instruct",
            "lmstudio",
            "qwen2.5-7b-instruct",
            4_500_000_000,
            display_name="Qwen2.5 7B Instruct",
            trained_for_tool_use=True,
            max_context_length=32768,
        ),
        _model("lmstudio:big-70b", "lmstudio", "big-70b", 40_000_000_000),
    ]

    async def fake_discover(include_embeddings: bool = False) -> Any:
        assert include_embeddings is False
        return models, {}

    monkeypatch.setattr(finder, "discover_all_models", fake_discover)

    calls: list[tuple[tuple[str, ...], float]] = []

    async def fake_run_lms(*args: str, timeout_sec: float = 5.0) -> str:
        calls.append((args, timeout_sec))
        if args[1] == "big-70b":
            raise asyncio.TimeoutError("lms estimate timed out")
        return (
            "Estimated GPU Memory: 4.11 GiB\n"
            "Estimated Total Memory: 4.11 GiB\n"
            "Estimate: Fits comfortably.\n"
        )

    monkeypatch.setattr(finder, "run_lms", fake_run_lms)

    first = await finder.get_installed_model_fit()
    assert isinstance(first, InstalledFitResponse)
    assert first.hardware == snapshot
    assert first.budget.vram_free_mb == 6144.0
    assert len(first.recommendations) == 3
    scores = [item.fit_score for item in first.recommendations]
    assert scores == sorted(scores, reverse=True)

    by_key = {item.model_key: item for item in first.recommendations}
    qwen = by_key["qwen2.5-7b-instruct"]
    assert qwen.estimate_source == "lms_estimate"
    assert qwen.estimated_vram_mb == pytest.approx(4.11 * 1024, abs=0.1)
    assert qwen.estimated_total_mb == pytest.approx(4.11 * 1024, abs=0.1)
    assert qwen.trained_for_tool_use is True
    assert qwen.max_context_length == 32768
    assert "LM Studio estimate" in qwen.reason

    big = by_key["big-70b"]
    assert big.estimate_source == "size_heuristic"
    assert big.fit_tier == "wont_fit"
    assert "Estimated from model size" in big.reason
    assert by_key["llama3.1:8b"].estimate_source == "size_heuristic"

    assert ("load", "qwen2.5-7b-instruct", "--estimate-only") in [a for a, _ in calls]
    assert all(timeout == 6.0 for _, timeout in calls)

    await finder.get_installed_model_fit()
    qwen_calls = [
        args for args, _ in calls if args[1] == "qwen2.5-7b-instruct"
    ]
    assert len(qwen_calls) == 1  # successful estimates are cached for five minutes


class _FakeResponse:
    def __init__(self, payload: Any) -> None:
        self.payload = payload

    def raise_for_status(self) -> None:
        return None

    def json(self) -> Any:
        return self.payload


class _FakeAsyncClient:
    payload: list[dict[str, Any]] = []
    instances: list["_FakeAsyncClient"] = []

    def __init__(self, **_kwargs: Any) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        type(self).instances.append(self)

    async def __aenter__(self) -> "_FakeAsyncClient":
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def get(self, path: str, params: dict[str, Any]) -> _FakeResponse:
        self.calls.append((path, params))
        return _FakeResponse(type(self).payload)


_HF_PAYLOAD = [
    {
        "id": "TheBloke/Mistral-7B-Instruct-v0.2-GGUF",
        "downloads": 5000,
        "likes": 100,
        "tags": ["gguf", "mistral"],
        "siblings": [
            {"rfilename": "mistral-7b-instruct-v0.2.Q4_K_M.gguf"},
            {"rfilename": "mistral-7b-instruct-v0.2.Q8_0.gguf"},
        ],
    },
    {
        "id": "Qwen/Qwen2.5-Coder-32B-Instruct-GGUF",
        "downloads": 9000,
        "likes": 200,
        "tags": ["gguf", "code", "tool-use"],
        "siblings": [{"rfilename": "Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf"}],
    },
    {
        "id": "ggml-org/4B-tiny-GGUF",
        "downloads": 1000,
        "likes": 30,
        "tags": ["gguf"],
        "siblings": [{"rfilename": "tiny-4b.Q4_K_M.gguf"}],
    },
    {
        "id": "someone/unknown-model-GGUF",
        "downloads": 100000,
        "likes": 1,
        "tags": ["gguf"],
        "siblings": [{"rfilename": "model.gguf"}],
    },
]


@pytest.mark.asyncio
async def test_search_downloadable_models_mocked_huggingface(
    monkeypatch: Any,
) -> None:
    snapshot = _snapshot()
    monkeypatch.setattr(finder, "get_hardware_snapshot", lambda: snapshot)

    class Client(_FakeAsyncClient):
        payload = _HF_PAYLOAD
        instances = []

    monkeypatch.setattr(finder.httpx, "AsyncClient", Client)

    response = await finder.search_downloadable_models()
    assert isinstance(response, FinderSearchResponse)
    assert response.hardware == snapshot
    assert response.query == ""
    assert response.use_case == "all"
    assert len(response.results) == 4

    path, params = Client.instances[-1].calls[0]
    assert path == "/api/models"
    assert params == {
        "search": "gguf",
        "filter": "gguf",
        "sort": "downloads",
        "direction": "-1",
        "limit": 15,
        "full": "true",
    }

    by_repo = {result.repo_id: result for result in response.results}
    mistral = by_repo["TheBloke/Mistral-7B-Instruct-v0.2-GGUF"]
    assert mistral.author == "TheBloke"
    assert mistral.model_name == "Mistral-7B-Instruct-v0.2"
    assert mistral.recommended_quant == "Q4_K_M"
    assert mistral.estimated_size_gb == pytest.approx(4.2, abs=0.01)
    assert mistral.fit_tier == "full_gpu"
    assert mistral.lms_install_command == (
        "lms get TheBloke/Mistral-7B-Instruct-v0.2-GGUF --gguf -y"
    )
    assert mistral.downloads == 5000 and mistral.likes == 100

    coder = by_repo["Qwen/Qwen2.5-Coder-32B-Instruct-GGUF"]
    assert coder.estimated_size_gb == pytest.approx(19.2, abs=0.01)
    assert coder.fit_tier == "hybrid_gpu_ram"
    assert coder.tool_calling_likely is True
    assert "tool-use" in coder.tags

    unknown = by_repo["someone/unknown-model-GGUF"]
    assert unknown.estimated_size_gb is None
    assert unknown.fit_tier == "wont_fit"
    assert unknown.fit_score == 0.0

    # Best fit outranks raw popularity; unknown sizes sink to the bottom.
    assert [result.repo_id for result in response.results] == [
        "ggml-org/4B-tiny-GGUF",
        "TheBloke/Mistral-7B-Instruct-v0.2-GGUF",
        "Qwen/Qwen2.5-Coder-32B-Instruct-GGUF",
        "someone/unknown-model-GGUF",
    ]


@pytest.mark.asyncio
async def test_search_use_case_presets_and_command_failures(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(finder, "get_hardware_snapshot", _snapshot)

    class Client(_FakeAsyncClient):
        payload = _HF_PAYLOAD[:1]
        instances = []

    monkeypatch.setattr(finder.httpx, "AsyncClient", Client)

    await finder.search_downloadable_models(use_case="coding", limit=3)
    assert Client.instances[-1].calls[0][1]["search"] == "qwen coder gguf"
    assert Client.instances[-1].calls[0][1]["limit"] == 3

    expected = {
        "seo_writing": "gemma instruct gguf",
        "tool_calling": "qwen tools gguf",
        "lightweight": "4b gguf",
    }
    for use_case, term in expected.items():
        await finder.search_downloadable_models(use_case=use_case)
        assert Client.instances[-1].calls[0][1]["search"] == term

    await finder.search_downloadable_models(query="Phi-3", use_case="all")
    assert Client.instances[-1].calls[0][1]["search"] == "Phi-3"

    class FailingClient(_FakeAsyncClient):
        instances = []

        async def get(self, path: str, params: dict[str, Any]) -> _FakeResponse:
            raise httpx.ConnectError("offline")

    monkeypatch.setattr(finder.httpx, "AsyncClient", FailingClient)
    failed = await finder.search_downloadable_models()
    assert failed.results == []
    assert failed.budget.vram_free_mb == 6144.0


def test_finder_install_request_rejects_shell_metacharacters() -> None:
    request = FinderInstallRequest(target="TheBloke/Mistral-7B-Instruct-GGUF")
    assert request.provider == "lmstudio"
    assert request.target == "TheBloke/Mistral-7B-Instruct-GGUF"

    invalid = [
        "",
        "a;rm -rf /",
        "a && b",
        "a|b",
        "$(whoami)",
        "`whoami`",
        "a b",
        "-flag",
        "a'b",
        'a"b',
        "a>b",
        "a$b",
        "rm\nls",
        "a\\b",
    ]
    for target in invalid:
        with pytest.raises(ValidationError):
            FinderInstallRequest(target=target)


class _FakeStdout:
    def __init__(self, lines: list[str]) -> None:
        self._lines = list(lines)

    async def readline(self) -> bytes:
        if not self._lines:
            return b""
        return (self._lines.pop(0) + "\n").encode()


class _FakeProcess:
    def __init__(self, lines: list[str], returncode: int = 0) -> None:
        self.stdout = _FakeStdout(lines)
        self.returncode = returncode
        self.killed = False

    async def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:
        self.killed = True


@pytest.mark.asyncio
async def test_install_job_manager_streams_and_completes(monkeypatch: Any) -> None:
    process = _FakeProcess(["line1", "line2", "line3", "line4", "line5"])
    targets: list[str] = []

    async def fake_process(target: str) -> _FakeProcess:
        targets.append(target)
        return process

    monkeypatch.setattr(finder, "_create_install_process", fake_process)

    manager = finder.InstallJobManager(timeout_sec=5.0, tail_lines=3)
    job = manager.start_install("user/model-GGUF")
    assert job.status == "downloading"
    assert job.command == "lms get user/model-GGUF --gguf -y"
    assert job.output_tail == []
    assert manager.get_job("missing") is None

    final = await manager.wait_for_job(job.job_id)
    assert targets == ["user/model-GGUF"]
    assert final is not None
    assert final.status == "completed"
    assert final.error is None
    assert final.output_tail == ["line3", "line4", "line5"]
    snapshot = manager.get_job(job.job_id)
    assert snapshot is not None and snapshot.status == "completed"
    assert snapshot is not final

    with pytest.raises(ValueError, match="Invalid LM Studio model target"):
        manager.start_install("model;rm -rf /")


@pytest.mark.asyncio
async def test_install_job_manager_handles_failures_and_timeouts(
    monkeypatch: Any,
) -> None:
    failed_process = _FakeProcess(["download failed"], returncode=2)

    async def failed_create(_target: str) -> _FakeProcess:
        return failed_process

    monkeypatch.setattr(finder, "_create_install_process", failed_create)
    manager = finder.InstallJobManager(timeout_sec=1.0)
    job = manager.start_install("user/broken-GGUF")
    final = await manager.wait_for_job(job.job_id)
    assert final is not None
    assert final.status == "failed"
    assert "code 2" in (final.error or "")
    assert final.output_tail == ["download failed"]

    class _BlockingStdout:
        async def readline(self) -> bytes:
            await asyncio.Event().wait()
            return b""

    class _HangingProcess:
        def __init__(self) -> None:
            self.stdout = _BlockingStdout()
            self.killed = False

        async def wait(self) -> int:
            return 1

        def kill(self) -> None:
            self.killed = True

    hanging = _HangingProcess()

    async def hanging_create(_target: str) -> _HangingProcess:
        return hanging

    monkeypatch.setattr(finder, "_create_install_process", hanging_create)
    timeout_manager = finder.InstallJobManager(timeout_sec=0.05)
    timeout_job = timeout_manager.start_install("user/slow-GGUF")
    timed_out = await timeout_manager.wait_for_job(timeout_job.job_id)
    assert timed_out is not None
    assert timed_out.status == "failed"
    assert "timed out" in (timed_out.error or "")
    assert hanging.killed is True


@pytest.fixture()
def client(monkeypatch: Any) -> Any:
    async def fake_init_db() -> None:
        return None

    monkeypatch.setattr(app_main, "init_db", fake_init_db)

    async def fake_installed_fit() -> InstalledFitResponse:
        return InstalledFitResponse(
            hardware=_snapshot(),
            budget=finder.compute_hardware_budget(_snapshot()),
            recommendations=[
                InstalledModelFit(
                    model_id="lmstudio:test",
                    provider="lmstudio",
                    model_key="test",
                    display_name="Test",
                    size_gb=1.0,
                    estimated_vram_mb=1024.0,
                    estimated_total_mb=1024.0,
                    fit_tier="full_gpu",
                    fit_label="Full GPU",
                    fit_score=95.0,
                    estimate_source="size_heuristic",
                    reason="Fits.",
                )
            ],
        )

    async def fake_search(q: str, use_case: str, limit: int) -> FinderSearchResponse:
        return FinderSearchResponse(
            query=q,
            use_case=use_case,
            hardware=_snapshot(),
            budget=finder.compute_hardware_budget(_snapshot()),
            results=[
                FinderSearchResult(
                    repo_id="user/model-GGUF",
                    model_name="model",
                    fit_tier="full_gpu",
                    fit_label="Full GPU",
                    fit_score=90.0,
                    lms_install_command="lms get user/model-GGUF --gguf -y",
                    reason="Fits.",
                )
            ],
        )

    monkeypatch.setattr(finder, "get_installed_model_fit", fake_installed_fit)
    monkeypatch.setattr(finder, "search_downloadable_models", fake_search)

    job = FinderInstallJob(
        job_id="job-1",
        provider="lmstudio",
        target="user/model-GGUF",
        status="downloading",
        command="lms get user/model-GGUF --gguf -y",
    )
    monkeypatch.setattr(
        finder.install_job_manager, "start_install", lambda target: job
    )
    monkeypatch.setattr(
        finder.install_job_manager,
        "get_job",
        lambda job_id: job if job_id == "job-1" else None,
    )

    with TestClient(app_main.app) as test_client:
        yield test_client


def test_installed_fit_endpoint(client: TestClient) -> None:
    response = client.get("/api/finder/installed-fit")
    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {"hardware", "budget", "recommendations"}
    assert payload["recommendations"][0]["model_id"] == "lmstudio:test"
    assert payload["budget"]["vram_free_mb"] == 6144.0


def test_search_endpoint(client: TestClient) -> None:
    response = client.get(
        "/api/finder/search", params={"q": "tiny", "use_case": "coding", "limit": 2}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["query"] == "tiny"
    assert payload["use_case"] == "coding"
    assert payload["results"][0]["lms_install_command"] == (
        "lms get user/model-GGUF --gguf -y"
    )


def test_install_endpoints(client: TestClient) -> None:
    response = client.post(
        "/api/finder/install", json={"target": "user/model-GGUF"}
    )
    assert response.status_code == 202
    payload = response.json()
    assert payload["job_id"] == "job-1"
    assert payload["status"] == "downloading"
    assert payload["provider"] == "lmstudio"

    bad = client.post("/api/finder/install", json={"target": "model;rm -rf /"})
    assert bad.status_code == 422

    found = client.get("/api/finder/install/job-1")
    assert found.status_code == 200
    assert found.json()["target"] == "user/model-GGUF"

    missing = client.get("/api/finder/install/missing")
    assert missing.status_code == 404
