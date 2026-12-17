"""Live model discovery for Ollama and LM Studio."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from collections.abc import Mapping
from typing import Any

import httpx

from app.config import Settings, settings
from app.schemas import DiscoveredModel, ProviderStatus, ProviderType

_LIST_KEYS = ("models", "data", "instances", "running")
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, str):
        if value.strip().lower() in {"true", "1", "yes"}:
            return True
        if value.strip().lower() in {"false", "0", "no"}:
            return False
        return None
    return bool(value)


def _model_list(payload: Any) -> list[Mapping[str, Any]]:
    """Normalize API/CLI payloads to a list of model dictionaries."""
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, Mapping)]
    if isinstance(payload, Mapping):
        for key in _LIST_KEYS:
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, Mapping)]
        if payload:
            return [payload]
    return []


_MODEL_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,254}$")


def validate_model_key(key: str) -> str:
    """Reject provider keys that could be parsed as CLI flags or injected."""
    if not _MODEL_KEY_RE.fullmatch(key):
        raise ValueError(f"Unsafe model key for CLI use: {key!r}")
    return key


def decode_cli_json(text: str) -> Any:
    """Parse CLI output that may contain JSON plus surrounding log lines."""
    stripped = text.strip()
    if not stripped:
        return []
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    decoded: list[Any] = []
    index = 0
    while index < len(stripped):
        candidates = [
            position
            for position in (stripped.find("[", index), stripped.find("{", index))
            if position != -1
        ]
        if not candidates:
            break
        start = min(candidates)
        try:
            value, end = decoder.raw_decode(stripped, start)
        except json.JSONDecodeError:
            index = start + 1
            continue
        decoded.append(value)
        index = end
    if len(decoded) == 1:
        return decoded[0]
    merged: list[Any] = []
    for value in decoded:
        if isinstance(value, list):
            merged.extend(value)
        elif isinstance(value, Mapping):
            nested = next(
                (
                    value[key]
                    for key in _LIST_KEYS
                    if isinstance(value.get(key), list)
                ),
                None,
            )
            merged.extend(nested if nested is not None else [value])
    return merged


def _format_param_count(value: Any) -> str | None:
    count = _as_int(value)
    if count is None:
        return None
    if count >= 1_000_000_000:
        return f"{count / 1_000_000_000:.1f}B"
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    return str(count)


def _ollama_model_key(entry: Mapping[str, Any]) -> str:
    return _text(entry.get("name")) or _text(entry.get("model")) or ""


def matches_loaded_key(loaded_key: str, model_key: str) -> bool:
    """Match an exact key or an LM Studio ``key@N`` instance variant."""
    return loaded_key == model_key or loaded_key.startswith(f"{model_key}@")


def ollama_loaded_keys(payload: Any) -> set[str]:
    """Return exact loaded Ollama keys; tags are never conflated."""
    keys: set[str] = set()
    for entry in _model_list(payload):
        key = _ollama_model_key(entry)
        if key:
            keys.add(key)
    return keys


def lmstudio_loaded_keys(payload: Any, *, loaded_only: bool = False) -> set[str]:
    """Extract loaded model keys from an lms ps or /api/v0/models payload."""
    keys: set[str] = set()
    for entry in _model_list(payload):
        key = _lmstudio_model_key(entry)
        if not key:
            continue
        if loaded_only:
            state = _text(entry.get("state"))
            is_loaded = state == "loaded" or bool(
                _as_bool(entry.get("loadedInstances"))
                or _as_bool(entry.get("loaded"))
            )
            if not is_loaded:
                continue
        keys.add(key)
    return keys


def unsloth_headers(config: Settings | None = None) -> dict[str, str]:
    """Return Bearer auth headers when an Unsloth Studio API key is configured."""
    active = config or settings
    api_key = active.unsloth_api_key.strip()
    return {"Authorization": f"Bearer {api_key}"} if api_key else {}


def _unsloth_model_key(entry: Mapping[str, Any]) -> str:
    for name in ("id", "model_path", "modelPath", "modelKey", "model_key", "name"):
        key = _text(entry.get(name))
        if key:
            return key
    return ""


def matches_unsloth_key(loaded_key: str, model_key: str) -> bool:
    """Match exact Unsloth IDs, active bare display_name IDs, and quantized forms."""
    if matches_loaded_key(loaded_key, model_key):
        return True
    loaded_tail = loaded_key.strip().lower().split(":", 1)[0].rsplit("/", 1)[-1]
    model_tail = model_key.strip().lower().split(":", 1)[0].rsplit("/", 1)[-1]
    if loaded_tail and loaded_tail == model_tail:
        return True
    return loaded_key.strip().lower() == model_key.strip().lower()


def _is_unsloth_entry_loaded(entry: Mapping[str, Any]) -> bool:
    loaded = _as_bool(entry.get("loaded"))
    if loaded is True:
        return True
    status = entry.get("status")
    if isinstance(status, Mapping) and _text(status.get("value")) == "loaded":
        return True
    return _text(entry.get("state")) == "loaded"


def unsloth_reports_loaded_state(payload: Any) -> bool:
    """Whether an Unsloth /v1/models payload carries explicit loaded-state fields."""
    return any(
        "loaded" in entry or "status" in entry or "state" in entry
        for entry in _model_list(payload)
    )


def unsloth_loaded_keys(payload: Any) -> set[str]:
    """Extract loaded model keys from an Unsloth Studio /v1/models payload."""
    keys: set[str] = set()
    for entry in _model_list(payload):
        key = _unsloth_model_key(entry)
        if key and _is_unsloth_entry_loaded(entry):
            keys.add(key)
    return keys


def _ollama_details(details: Mapping[str, Any], key: str) -> dict[str, Any]:
    """Extract metadata from an Ollama /api/show response."""
    info = details.get(key) if isinstance(details, Mapping) else None
    if not isinstance(info, Mapping):
        info = {}
    info_details = info.get("details") if isinstance(info.get("details"), Mapping) else {}
    model_info = (
        info.get("modelinfo") if isinstance(info.get("modelinfo"), Mapping) else {}
    )
    architecture = _text(model_info.get("general.architecture")) or _text(
        info_details.get("family")
    )
    context_length = _as_int(info.get("context_length"))
    if context_length is None:
        for name, value in model_info.items():
            if name.endswith(".context_length") or name == "context_length":
                context_length = _as_int(value)
                if context_length is not None:
                    break
    capabilities = [
        _text(capability)
        for capability in (info.get("capabilities") or [])
        if _text(capability)
    ]
    vision = "vision" in capabilities or any(
        "vision" in str(name).lower() for name in model_info
    )
    return {
        "params": _text(info_details.get("parameter_size"))
        or _format_param_count(model_info.get("general.parameter_count")),
        "quantization": _text(info_details.get("quantization_level")),
        "architecture": architecture,
        "size_bytes": _as_int(info.get("size")),
        "max_context_length": context_length,
        "capabilities": capabilities,
        "trained_for_tool_use": ("tools" in capabilities) if info else None,
        "vision": vision,
    }


def parse_ollama_models(
    tags_payload: Any,
    ps_payload: Any,
    show_payloads: Mapping[str, Any] | None = None,
) -> list[DiscoveredModel]:
    """Convert real Ollama /api/tags, /api/ps, and /api/show payloads to models."""
    loaded = ollama_loaded_keys(ps_payload)
    show_payloads = show_payloads or {}
    models: list[DiscoveredModel] = []
    for entry in _model_list(tags_payload):
        key = _ollama_model_key(entry)
        if not key:
            continue
        details = _ollama_details(show_payloads, key)
        entry_details = (
            entry.get("details") if isinstance(entry.get("details"), Mapping) else {}
        )
        capabilities = list(details["capabilities"])
        if details["trained_for_tool_use"] is None and "tools" in capabilities:
            details["trained_for_tool_use"] = True
        is_embedding = "embedding" in capabilities or "embed" in key.lower()
        if is_embedding and "embedding" not in capabilities:
            capabilities.append("embedding")
        models.append(
            DiscoveredModel(
                id=f"ollama:{key}",
                provider="ollama",
                model_key=key,
                display_name=key,
                model_type="embedding" if is_embedding else "llm",
                params=details["params"]
                or _text(entry_details.get("parameter_size")),
                quantization=details["quantization"]
                or _text(entry_details.get("quantization_level")),
                architecture=details["architecture"]
                or _text(entry_details.get("family")),
                size_bytes=_as_int(entry.get("size")) or details["size_bytes"],
                max_context_length=details["max_context_length"],
                trained_for_tool_use=details["trained_for_tool_use"],
                vision=bool(details["vision"]),
                is_loaded=key in loaded,
                capabilities=capabilities,
            )
        )
    return models


def _lmstudio_model_key(entry: Mapping[str, Any]) -> str:
    for name in ("modelKey", "model_key", "key", "id"):
        key = _text(entry.get(name))
        if key:
            return key
    return ""


def _lmstudio_quantization(entry: Mapping[str, Any]) -> str | None:
    quantization = entry.get("quantization")
    if isinstance(quantization, Mapping):
        return _text(quantization.get("name"))
    return _text(quantization)


def parse_lmstudio_models(
    listing_payload: Any,
    running_payload: Any,
) -> list[DiscoveredModel]:
    """Convert real LM Studio CLI/API payloads to discovered models."""
    loaded_keys = [
        _lmstudio_model_key(entry)
        for entry in _model_list(running_payload)
        if _lmstudio_model_key(entry)
    ]
    models: list[DiscoveredModel] = []
    for entry in _model_list(listing_payload):
        key = _lmstudio_model_key(entry)
        if not key:
            continue
        model_type_value = _text(entry.get("type")) or ""
        is_embedding = model_type_value.lower() == "embedding" or "embed" in key.lower()
        capabilities = [
            _text(capability)
            for capability in (entry.get("capabilities") or [])
            if _text(capability)
        ]
        tools = _as_bool(entry.get("trainedForToolUse"))
        if tools is None:
            tools = _as_bool(entry.get("trained_for_tool_use"))
        vision = bool(_as_bool(entry.get("vision")))
        if tools and "tools" not in capabilities:
            capabilities.append("tools")
        if vision and "vision" not in capabilities:
            capabilities.append("vision")
        if is_embedding and "embedding" not in capabilities:
            capabilities.append("embedding")

        is_loaded = any(matches_loaded_key(loaded, key) for loaded in loaded_keys)
        state = _text(entry.get("state"))
        if not is_loaded and (tools is not None or state):
            is_loaded = state == "loaded" or bool(
                _as_bool(entry.get("loadedInstances"))
                or _as_bool(entry.get("loaded"))
            )

        models.append(
            DiscoveredModel(
                id=f"lmstudio:{key}",
                provider="lmstudio",
                model_key=key,
                display_name=(
                    _text(entry.get("displayName"))
                    or _text(entry.get("display_name"))
                    or key
                ),
                model_type="embedding" if is_embedding else "llm",
                params=_text(entry.get("paramsString"))
                or _text(entry.get("params")),
                quantization=_lmstudio_quantization(entry),
                architecture=_text(entry.get("architecture")),
                size_bytes=_as_int(entry.get("sizeBytes"))
                or _as_int(entry.get("size_bytes")),
                max_context_length=_as_int(entry.get("maxContextLength"))
                or _as_int(entry.get("max_context_length"))
                or _as_int(entry.get("contextLength")),
                trained_for_tool_use=tools,
                vision=vision,
                is_loaded=is_loaded,
                capabilities=capabilities,
            )
        )
    return models


async def run_lms(*args: str, timeout_sec: float = 5.0) -> str:
    """Execute an lms CLI command and return its standard output."""
    process = await asyncio.create_subprocess_exec(
        settings.lms_cli_path,
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        creationflags=_SUBPROCESS_FLAGS,
    )
    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=timeout_sec
        )
    except asyncio.TimeoutError:
        process.kill()
        await process.wait()
        raise
    output = stdout.decode("utf-8", errors="replace")
    if process.returncode != 0:
        message = stderr.decode("utf-8", errors="replace").strip()
        raise RuntimeError(
            f"lms {' '.join(args)} failed with code {process.returncode}: {message}"
        )
    return output


async def discover_ollama_models() -> tuple[list[DiscoveredModel], ProviderStatus]:
    """Discover Ollama models from the live API, returning [] when unreachable."""
    try:
        async with httpx.AsyncClient(
            base_url=settings.ollama_base_url, timeout=3.0
        ) as client:
            tags_response = await client.get("/api/tags")
            tags_response.raise_for_status()
            ps_response = await client.get("/api/ps")
            ps_response.raise_for_status()
            tags_payload = tags_response.json()
            ps_payload = ps_response.json()
            show_payloads: dict[str, Any] = {}
            semaphore = asyncio.Semaphore(8)

            async def fetch_show(key: str) -> tuple[str, Any]:
                async with semaphore:
                    try:
                        show_response = await client.post(
                            "/api/show", json={"name": key}
                        )
                        show_response.raise_for_status()
                        return key, show_response.json()
                    except (httpx.HTTPError, ValueError):
                        return key, {}

            keys = [
                key
                for entry in _model_list(tags_payload)
                if (key := _ollama_model_key(entry))
            ]
            for key, payload in await asyncio.gather(
                *(fetch_show(key) for key in keys)
            ):
                show_payloads[key] = payload
            models = parse_ollama_models(tags_payload, ps_payload, show_payloads)
            return models, ProviderStatus(
                reachable=True, model_count=len(models), source="api"
            )
    except (httpx.HTTPError, ValueError, OSError) as exc:
        return [], ProviderStatus(reachable=False, error=str(exc), source="api")


async def _discover_lmstudio_via_api() -> tuple[Any, Any, str, bool]:
    """Fall back to HTTP, preserving loaded state and metadata when possible."""
    async with httpx.AsyncClient(base_url=settings.lmstudio_base_url, timeout=3.0) as client:
        last_error: Exception | None = None
        for endpoint, source in (
            ("/api/v0/models", "api-v0"),
            ("/v1/models", "api-v1"),
        ):
            try:
                response = await client.get(endpoint)
                response.raise_for_status()
                payload = response.json()
                # /api/v0/models exposes state, loadedInstances, size and context.
                # /v1/models is limited to ids, so report that to the UI.
                limited = source == "api-v1"
                return payload, ({} if limited else payload), source, limited
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
        raise RuntimeError(f"LM Studio API unreachable: {last_error}")


async def discover_lmstudio_models() -> tuple[list[DiscoveredModel], ProviderStatus]:
    """Discover LM Studio models from lms CLI, falling back to its HTTP API."""
    cli_error: Exception | None = None
    try:
        results = await asyncio.gather(
            run_lms("ls", "--json"),
            run_lms("ps", "--json"),
            return_exceptions=True,
        )
        if any(isinstance(result, BaseException) for result in results):
            first_error = next(
                result for result in results if isinstance(result, BaseException)
            )
            raise first_error
        listing_text, running_text = results
        listing = decode_cli_json(listing_text)
        running = decode_cli_json(running_text)
        models = parse_lmstudio_models(listing, running)
        return models, ProviderStatus(
            reachable=True, model_count=len(models), source="cli"
        )
    except (OSError, RuntimeError, asyncio.TimeoutError, ValueError) as exc:
        cli_error = exc

    try:
        listing, running, source, limited = await _discover_lmstudio_via_api()
    except (httpx.HTTPError, RuntimeError, ValueError, OSError) as exc:
        return [], ProviderStatus(
            reachable=False,
            error=f"CLI: {cli_error}; API: {exc}",
            source="unavailable",
        )
    models = parse_lmstudio_models(listing, running)
    return models, ProviderStatus(
        reachable=True, model_count=len(models), source=source, limited=limited
    )


def parse_unsloth_models(payload: Any) -> list[DiscoveredModel]:
    """Convert live Unsloth Studio /v1/models or /api/models/ payloads to models."""
    models: list[DiscoveredModel] = []
    for entry in _model_list(payload):
        key = _unsloth_model_key(entry)
        if not key:
            continue
        model_type_value = _text(entry.get("type")) or ""
        is_embedding = model_type_value.lower() == "embedding" or "embed" in key.lower()
        capabilities = [
            _text(capability)
            for capability in (entry.get("capabilities") or [])
            if _text(capability)
        ]
        tools = _as_bool(entry.get("trainedForToolUse"))
        if tools is None:
            tools = _as_bool(entry.get("trained_for_tool_use"))
        vision = bool(_as_bool(entry.get("vision")))
        if tools and "tools" not in capabilities:
            capabilities.append("tools")
        if vision and "vision" not in capabilities:
            capabilities.append("vision")
        if is_embedding and "embedding" not in capabilities:
            capabilities.append("embedding")
        quantization = _text(entry.get("quant")) or _lmstudio_quantization(entry)
        models.append(
            DiscoveredModel(
                id=f"unsloth:{key}",
                provider="unsloth",
                model_key=key,
                display_name=(
                    _text(entry.get("display_name"))
                    or _text(entry.get("displayName"))
                    or _text(entry.get("name"))
                    or key
                ),
                model_type="embedding" if is_embedding else "llm",
                params=_text(entry.get("params")) or _text(entry.get("paramsString")),
                quantization=quantization,
                architecture=_text(entry.get("architecture")),
                size_bytes=_as_int(entry.get("size_bytes"))
                or _as_int(entry.get("sizeBytes"))
                or _as_int(entry.get("size")),
                max_context_length=_as_int(entry.get("max_context_length"))
                or _as_int(entry.get("maxContextLength"))
                or _as_int(entry.get("context_length")),
                trained_for_tool_use=tools,
                vision=vision,
                is_loaded=_is_unsloth_entry_loaded(entry),
                capabilities=capabilities,
            )
        )
    # When a local model is loaded via ref:, /v1/models emits both a bare loaded
    # entry (id == display_name) and the unloaded catalog entry (org/name). Merge them.
    bare_loaded = {
        m.model_key.lower(): m for m in models if m.is_loaded and "/" not in m.model_key
    }
    if not bare_loaded:
        return models
    merged: list[DiscoveredModel] = []
    consumed_bare: set[str] = set()
    for model in models:
        bare_key = model.model_key.lower()
        if bare_key in bare_loaded and any(
            other is not model
            and (
                other.display_name.lower() == bare_key
                or other.model_key.rsplit("/", 1)[-1].lower() == bare_key
            )
            for other in models
        ):
            continue
        match = bare_loaded.get(model.display_name.lower()) or bare_loaded.get(
            model.model_key.rsplit("/", 1)[-1].lower()
        )
        if match is not None and match is not model:
            consumed_bare.add(match.model_key.lower())
            model = model.model_copy(
                update={
                    "is_loaded": True,
                    "max_context_length": match.max_context_length or model.max_context_length,
                }
            )
        merged.append(model)
    return merged


async def discover_unsloth_models() -> tuple[list[DiscoveredModel], ProviderStatus]:
    """Discover models from a running Unsloth Studio server, returning [] offline."""
    try:
        async with httpx.AsyncClient(
            base_url=settings.unsloth_base_url,
            headers=unsloth_headers(),
            timeout=3.0,
        ) as client:
            last_error: Exception | None = None
            for endpoint in ("/v1/models", "/api/models/"):
                try:
                    response = await client.get(endpoint)
                    response.raise_for_status()
                    payload = response.json()
                    models = parse_unsloth_models(payload)
                    return models, ProviderStatus(
                        reachable=True, model_count=len(models), source="api"
                    )
                except (httpx.HTTPError, ValueError) as exc:
                    last_error = exc
                    if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
                        401,
                        403,
                    ):
                        raise
            if last_error is not None:
                raise last_error
    except (httpx.HTTPError, ValueError, OSError) as exc:
        return [], ProviderStatus(reachable=False, error=str(exc), source="api")
    return [], ProviderStatus(reachable=False, error="Unsloth Studio unreachable", source="api")


async def discover_all_models(
    include_embeddings: bool = False,
) -> tuple[list[DiscoveredModel], dict[ProviderType, ProviderStatus]]:
    """Discover all local providers and optionally drop embedding models."""
    ollama_models, ollama_status = await discover_ollama_models()
    lmstudio_models, lmstudio_status = await discover_lmstudio_models()
    unsloth_models, unsloth_status = await discover_unsloth_models()
    models = [*ollama_models, *lmstudio_models, *unsloth_models]
    if not include_embeddings:
        models = [model for model in models if model.model_type == "llm"]
    return models, {
        "ollama": ollama_status,
        "lmstudio": lmstudio_status,
        "unsloth": unsloth_status,
    }
