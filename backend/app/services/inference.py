"""Unified async streaming inference client for Ollama and LM Studio."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx

from app.config import Settings, settings
from app.schemas import DiscoveredModel
from app.services.discovery import unsloth_headers

_TOOL_CALL_BLOCK = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)
_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


@dataclass
class InferenceResult:
    """Normalized output and measured telemetry for one streaming completion."""

    text: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    ttft_ms: float = 0.0
    duration_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    tokens_per_sec: float = 0.0
    tool_mode: str = "native"
    error: str | None = None
    chunks: list[str] = field(default_factory=list)


class _ToolCallingUnsupported(Exception):
    """Raised when a provider rejects native tool calling for its model template."""


_TOOL_UNSUPPORTED_MARKERS = (
    "tool calling",
    "tools are not supported",
    "does not support tools",
    "unsupported tool",
    "tool_use is not supported",
    "function calling is not supported",
    "tool_choice",
)


def _error_text(body: bytes) -> str:
    """Extract a provider error message from a response body without guessing."""
    try:
        payload = json.loads(body.decode("utf-8", errors="replace"))
    except (TypeError, ValueError):
        return body.decode("utf-8", errors="replace").lower()
    if isinstance(payload, Mapping):
        error = payload.get("error")
        if isinstance(error, Mapping):
            error = error.get("message")
        if isinstance(error, str):
            return error.lower()
    return json.dumps(payload, ensure_ascii=False).lower()


def _is_chat_unsupported_error(exc: Exception) -> bool:
    """Detect a structured Ollama 400 that rejects chat for a decision model."""
    if not isinstance(exc, httpx.HTTPStatusError):
        return False
    if exc.response.status_code != 400:
        return False
    text = _error_text(exc.response.content)
    return "does not support" in text or "unsupported" in text or "unstructured" in text


def _is_tool_calling_unsupported(body: bytes) -> bool:
    """Only fall back when the provider explicitly rejects native tool calling."""
    text = _error_text(body)
    return any(marker in text for marker in _TOOL_UNSUPPORTED_MARKERS)


def _safe_int(value: Any, default: int = 0) -> int:
    """Coerce a provider tool index without aborting the stream."""
    try:
        return int(value or default)
    except (TypeError, ValueError):
        return default


def estimate_tokens(text: str) -> int:
    """Deterministic fallback token count when the provider omits token counts."""
    return (len(text) + 3) // 4


def _token_count(value: Any) -> int:
    """Coerce a provider-reported token count to a non-negative integer."""
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _arguments(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    return {}


def normalize_tool_call(raw: Any) -> dict[str, Any] | None:
    """Normalize native or prompt-based tool calls to name plus argument mapping."""
    if not isinstance(raw, Mapping):
        return None
    function = raw.get("function")
    if isinstance(function, Mapping):
        name = function.get("name")
        arguments = _arguments(function.get("arguments"))
    else:
        name = raw.get("name")
        arguments = _arguments(raw.get("arguments"))
    if not isinstance(name, str) or not name.strip():
        return None
    return {"name": name.strip(), "arguments": arguments}


def parse_prompt_tool_calls(text: str) -> list[dict[str, Any]]:
    """Extract <tool_call> blocks or a JSON tool-call array from plain text."""
    calls: list[dict[str, Any]] = []
    for match in _TOOL_CALL_BLOCK.findall(text):
        try:
            payload = json.loads(match)
        except (TypeError, ValueError):
            payload = _JSON_BLOCK.search(match)
            if payload is None:
                continue
            try:
                payload = json.loads(payload.group(1))
            except (TypeError, ValueError):
                continue
        if isinstance(payload, list):
            for item in payload:
                call = normalize_tool_call(item)
                if call is not None:
                    calls.append(call)
        else:
            call = normalize_tool_call(payload)
            if call is not None:
                calls.append(call)
    if calls:
        return calls

    candidates = [text.strip(), _FENCE.sub("", text.strip())]
    fenced = _JSON_BLOCK.search(text)
    if fenced is not None:
        candidates.append(fenced.group(1))
    for candidate in candidates:
        try:
            payload = json.loads(candidate)
        except (TypeError, ValueError):
            continue
        items = payload if isinstance(payload, list) else [payload]
        calls = [
            call
            for call in (normalize_tool_call(item) for item in items)
            if call is not None
        ]
        if calls:
            return calls
    return []


def wrap_messages_with_tool_prompt(
    messages: Sequence[Mapping[str, Any]], tools: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Build a prompt-based tool-calling fallback when native calling is rejected."""
    schemas = [
        {
            "name": tool.get("function", {}).get("name", tool.get("name")),
            "description": tool.get("function", {}).get(
                "description", tool.get("description", "")
            ),
            "parameters": tool.get("function", {}).get(
                "parameters", tool.get("parameters", {})
            ),
        }
        for tool in tools
    ]
    instruction = (
        "Native tool calling is unavailable for this model. Call tools by writing "
        "one block per tool in exactly this form:\n"
        '<tool_call>{"name": "tool_name", "arguments": {"key": "value"}}</tool_call>\n'
        "Use only the tools defined below and fill arguments with values from the "
        "conversation. You may emit several tool_call blocks in one reply. After the "
        "tool results are returned, provide the final answer in plain text.\n"
        f"Available tools: {json.dumps(schemas, ensure_ascii=False)}"
    )
    wrapped = [dict(message) for message in messages]
    system = {"role": "system", "content": instruction}
    if wrapped and wrapped[0].get("role") == "system":
        wrapped[0] = {
            "role": "system",
            "content": f"{wrapped[0].get('content', '')}\n\n{instruction}",
        }
    else:
        wrapped.insert(0, system)
    return wrapped


class InferenceClient:
    """Stream chat completions from either local provider with a common result."""

    def __init__(self, config: Settings | None = None) -> None:
        self.config = config or settings

    async def stream(
        self,
        model: DiscoveredModel,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None = None,
        *,
        timeout_sec: float = 300.0,
    ) -> InferenceResult:
        """Complete one turn, retrying rejected native tool calls as prompt calls."""
        tool_list = list(tools or [])
        if not tool_list:
            return await self._stream_once(model, messages, None, timeout_sec)
        try:
            return await self._stream_once(model, messages, tool_list, timeout_sec)
        except _ToolCallingUnsupported:
            result = await self._stream_once(
                model,
                wrap_messages_with_tool_prompt(messages, tool_list),
                None,
                timeout_sec,
            )
            result.tool_calls = parse_prompt_tool_calls(result.text)
            result.tool_mode = "prompt_fallback"
            return result

    async def system_one(
        self,
        model: DiscoveredModel,
        state: str,
        questions: dict[str, dict[str, Any]],
        *,
        timeout_sec: float = 120.0,
    ) -> InferenceResult:
        """Answer System 1 decision questions natively or through a JSON chat prompt."""
        if model.provider == "ollama" and "decision" in model.capabilities:
            return await self._system_one_native(model, state, questions, timeout_sec)
        try:
            return await self._system_one_chat(model, state, questions, timeout_sec)
        except (httpx.HTTPError, RuntimeError, ValueError) as exc:
            if model.provider == "ollama" and _is_chat_unsupported_error(exc):
                return await self._system_one_native(
                    model, state, questions, timeout_sec
                )
            raise

    async def _system_one_native(
        self,
        model: DiscoveredModel,
        state: str,
        questions: dict[str, dict[str, Any]],
        timeout_sec: float,
    ) -> InferenceResult:
        """Use the native Ollama /v1/systemone endpoint for a decision model."""
        payload = {"model": model.model_key, "state": state, "questions": questions}
        started = time.perf_counter()
        async with httpx.AsyncClient(
            base_url=self.config.ollama_base_url, timeout=timeout_sec
        ) as client:
            response = await client.post("/v1/systemone", json=payload)
            if response.status_code >= 400:
                raise RuntimeError(
                    f"System 1 request failed with {response.status_code}"
                )
            body = response.json()
        duration_ms = (time.perf_counter() - started) * 1000.0
        if not isinstance(body, Mapping):
            body = {}
        answers = body.get("answers")
        if not isinstance(answers, Mapping):
            answers = {}
        usage = body.get("usage")
        if not isinstance(usage, Mapping):
            usage = {}
        prompt_tokens = _token_count(usage.get("input_tokens"))
        completion_tokens = _token_count(usage.get("output_tokens"))
        text = json.dumps(answers, ensure_ascii=False)
        tokens_per_sec = (
            round(completion_tokens / (duration_ms / 1000.0), 2)
            if completion_tokens > 0 and duration_ms > 0
            else 0.0
        )
        return InferenceResult(
            text=text,
            ttft_ms=round(duration_ms, 2),
            duration_ms=round(duration_ms, 2),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            tokens_per_sec=tokens_per_sec,
            chunks=[text],
        )

    async def _system_one_chat(
        self,
        model: DiscoveredModel,
        state: str,
        questions: dict[str, dict[str, Any]],
        timeout_sec: float,
    ) -> InferenceResult:
        """Ask a generative model for the same decisions as one clean JSON object."""
        instruction = (
            "You are a precise decision engine. Answer every question about the "
            "provided state. Return a single JSON object and nothing else. Map each "
            "question id to one decision object: "
            '{"type": "noul", "noul": <probability from 0.0 to 1.0>}, '
            '{"type": "choice", "choice": "<exact criterion key>"}, or '
            '{"type": "score", "score": <number from 0 to N-1>}. '
            "Do not use markdown fences or add explanations."
        )
        messages = [
            {"role": "system", "content": instruction},
            {
                "role": "user",
                "content": (
                    f"STATE:\n{state}\n\n"
                    f"QUESTIONS:\n{json.dumps(questions, ensure_ascii=False)}\n\n"
                    "Return the JSON decision object now."
                ),
            },
        ]
        return await self.stream(model, messages, timeout_sec=timeout_sec)

    def _request_options(
        self,
        model: DiscoveredModel,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None,
    ) -> tuple[str, str, dict[str, Any]]:
        payload: dict[str, Any] = {
            "model": model.model_key,
            "messages": list(messages),
            "stream": True,
        }
        if tools:
            if model.provider == "ollama":
                payload["tools"] = [
                    tool.get("function", tool) for tool in tools
                ]
            else:
                payload["tools"] = list(tools)
                payload["tool_choice"] = "auto"
        if model.provider == "ollama":
            return (self.config.ollama_base_url, "/api/chat", payload)
        if model.provider == "lmstudio":
            return (self.config.lmstudio_base_url, "/v1/chat/completions", payload)
        if model.provider == "unsloth":
            return (self.config.unsloth_base_url, "/v1/chat/completions", payload)
        raise ValueError(f"Unsupported provider: {model.provider}")

    def _headers_for(self, model: DiscoveredModel) -> dict[str, str]:
        if model.provider == "unsloth":
            return unsloth_headers(self.config)
        return {}

    async def _stream_once(
        self,
        model: DiscoveredModel,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]] | None,
        timeout_sec: float,
    ) -> InferenceResult:
        base_url, path, payload = self._request_options(model, messages, tools)
        started = time.perf_counter()
        text_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        partial_calls: dict[int, dict[str, Any]] = {}
        prompt_tokens = 0
        completion_tokens = 0
        ttft_ms = 0.0

        async with httpx.AsyncClient(
            base_url=base_url,
            headers=self._headers_for(model),
            timeout=timeout_sec,
        ) as client:
            async with client.stream("POST", path, json=payload) as response:
                if response.status_code in (400, 422):
                    body = await response.aread()
                    if tools and _is_tool_calling_unsupported(body):
                        raise _ToolCallingUnsupported(
                            f"{model.provider} rejected native tool calling: "
                            f"{body.decode('utf-8', errors='replace')[:300]}"
                        )
                    raise RuntimeError(
                        f"Inference request failed with {response.status_code}: "
                        f"{body.decode('utf-8', errors='replace')[:300]}"
                    )
                if response.status_code >= 400:
                    raise RuntimeError(
                        f"Inference request failed with {response.status_code}"
                    )

                async for line in response.aiter_lines():
                    payload_line = line.strip()
                    if payload_line.startswith("data:"):
                        payload_line = payload_line[5:].strip()
                    if not payload_line or payload_line == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(payload_line)
                    except (TypeError, ValueError):
                        continue
                    if not isinstance(chunk, Mapping):
                        continue

                    if model.provider == "ollama":
                        message = chunk.get("message") or {}
                        content = message.get("content") or ""
                        raw_calls = message.get("tool_calls") or []
                        if chunk.get("prompt_eval_count") is not None:
                            prompt_tokens = _token_count(chunk["prompt_eval_count"])
                        if chunk.get("eval_count") is not None:
                            completion_tokens = _token_count(chunk["eval_count"])
                    else:
                        choices = chunk.get("choices") or []
                        delta = choices[0].get("delta") if choices else {}
                        delta = delta or {}
                        content = delta.get("content") or ""
                        raw_calls = delta.get("tool_calls") or []
                        usage = chunk.get("usage") or {}
                        if usage.get("prompt_tokens") is not None:
                            prompt_tokens = _token_count(usage["prompt_tokens"])
                        if usage.get("completion_tokens") is not None:
                            completion_tokens = _token_count(usage["completion_tokens"])

                    if content:
                        if ttft_ms == 0.0:
                            ttft_ms = (time.perf_counter() - started) * 1000.0
                        text_parts.append(str(content))

                    for raw_call in raw_calls:
                        if ttft_ms == 0.0:
                            ttft_ms = (time.perf_counter() - started) * 1000.0
                        if model.provider in {"lmstudio", "unsloth"}:
                            index = (
                                _safe_int(raw_call.get("index"))
                                if isinstance(raw_call, Mapping)
                                else 0
                            )
                            accumulated = partial_calls.setdefault(
                                index, {"name": "", "arguments": ""}
                            )
                            function = (
                                raw_call.get("function") or {}
                                if isinstance(raw_call, Mapping)
                                else {}
                            )
                            if function.get("name"):
                                accumulated["name"] = str(function["name"])
                            if function.get("arguments"):
                                accumulated["arguments"] += str(function["arguments"])
                        else:
                            # Ollama sends complete calls; keep every one, even when
                            # the model repeats a tool name with different arguments.
                            normalized = normalize_tool_call(raw_call)
                            if normalized is not None:
                                tool_calls.append(normalized)

        # LM Studio streams call fragments by index; normalize each completed call
        # once so two indices with the same tool name remain distinct calls.
        for index in sorted(partial_calls):
            normalized = normalize_tool_call(partial_calls[index])
            if normalized is not None:
                tool_calls.append(normalized)

        text = "".join(text_parts)
        duration_ms = (time.perf_counter() - started) * 1000.0
        if prompt_tokens <= 0:
            prompt_tokens = estimate_tokens(json.dumps(list(messages), ensure_ascii=False))
        if completion_tokens <= 0:
            completion_tokens = estimate_tokens(text)
        total_tokens = prompt_tokens + completion_tokens
        tokens_per_sec = (
            round(completion_tokens / (duration_ms / 1000.0), 2)
            if duration_ms > 0
            else 0.0
        )
        return InferenceResult(
            text=text,
            tool_calls=tool_calls,
            ttft_ms=round(ttft_ms, 2),
            duration_ms=round(duration_ms, 2),
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            tokens_per_sec=tokens_per_sec,
            chunks=text_parts,
        )
