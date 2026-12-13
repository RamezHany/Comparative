"""Regression tests for deterministic provider fallbacks and tolerant streaming."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest

from app.schemas import DiscoveredModel
from app.services import inference


def _model(provider: str = "ollama") -> DiscoveredModel:
    return DiscoveredModel(
        id=f"{provider}:test-model",
        provider=provider,  # type: ignore[arg-type]
        model_key="test-model",
        display_name="Test Model",
        model_type="llm",
    )


class FakeResponse:
    def __init__(self, body: bytes, lines: list[str], status_code: int) -> None:
        self.body = body
        self.lines = lines
        self.status_code = status_code

    async def aread(self) -> bytes:
        return self.body

    async def aiter_lines(self) -> AsyncIterator[str]:
        for line in self.lines:
            yield line


def _install_fake_client(
    monkeypatch: Any, responses: list[FakeResponse]
) -> list[list[tuple[str, dict[str, Any]]]]:
    all_calls: list[list[tuple[str, dict[str, Any]]]] = []

    class FakeClient:
        def __init__(self, **_kwargs: Any) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []
            all_calls.append(self.calls)

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        @asynccontextmanager
        async def stream(
            self, method: str, path: str, json: dict[str, Any]
        ) -> AsyncIterator[FakeResponse]:
            self.calls.append((path, json))
            yield responses.pop(0)

    monkeypatch.setattr(inference.httpx, "AsyncClient", FakeClient)
    return all_calls


def _status_error(status: int, payload: dict[str, Any]) -> httpx.HTTPStatusError:
    request = httpx.Request("POST", "http://localhost:11434/api/chat")
    response = httpx.Response(status, json=payload, request=request)
    return httpx.HTTPStatusError("rejected", request=request, response=response)


def test_structured_400_triggers_system_one_fallback() -> None:
    error = _status_error(400, {"error": "model does not support generate"})
    assert inference._is_chat_unsupported_error(error) is True
    assert inference._is_chat_unsupported_error(
        _status_error(500, {"error": "does not support generate"})
    ) is False
    assert inference._is_chat_unsupported_error(
        _status_error(400, {"error": "context length exceeded"})
    ) is False
    assert inference._is_chat_unsupported_error(
        RuntimeError("400 does not support generate")
    ) is False


def test_only_explicit_tool_errors_trigger_prompt_fallback() -> None:
    assert inference._is_tool_calling_unsupported(
        b'{"error": "This model does not support tool calling"}'
    ) is True
    assert inference._is_tool_calling_unsupported(
        b'{"error": "context length exceeded for tools prompt"}'
    ) is False


@pytest.mark.asyncio
async def test_context_length_400_is_surfaced_not_retried(
    monkeypatch: Any,
) -> None:
    calls = _install_fake_client(
        monkeypatch,
        [FakeResponse(b'{"error": "context length exceeded"}', [], 400)],
    )
    client = inference.InferenceClient()
    with pytest.raises(RuntimeError, match="context length exceeded"):
        await client.stream(
            _model(),
            [{"role": "user", "content": "hello"}],
            [{"type": "function", "function": {"name": "audit"}}],
        )
    assert len(calls[0]) == 1


@pytest.mark.asyncio
async def test_malformed_token_fields_and_tool_index_do_not_abort(
    monkeypatch: Any,
) -> None:
    lines = [
        json.dumps(
            {
                "choices": [{"delta": {"content": "hello"}}],
                "prompt_eval_count": "n/a",
                "eval_count": "n/a",
                "usage": {"prompt_tokens": "n/a", "completion_tokens": "n/a"},
            }
        ),
        json.dumps(
            {
                "choices": [
                    {
                        "delta": {
                            "content": " world",
                            "tool_calls": [
                                {
                                    "index": "n/a",
                                    "function": {"name": "audit", "arguments": "{}"},
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": "n/a", "completion_tokens": "n/a"},
            }
        ),
    ]
    _install_fake_client(monkeypatch, [FakeResponse(b"", lines, 200)])
    result = await inference.InferenceClient().stream(
        _model("lmstudio"), [{"role": "user", "content": "hello"}]
    )
    assert result.text == "hello world"
    assert result.tool_calls == [{"name": "audit", "arguments": {}}]
    assert result.prompt_tokens >= 0
    assert result.completion_tokens >= 0
