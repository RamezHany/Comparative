"""Strictly sequential model lifecycle management for Ollama, LM Studio, and Unsloth Studio."""

from __future__ import annotations

import asyncio
import subprocess
import time
from collections.abc import Mapping
from typing import Any

import httpx

from app.config import Settings, settings
from app.schemas import LifecycleStatus, ProviderType
from app.services.discovery import (
    decode_cli_json,
    lmstudio_loaded_keys,
    matches_loaded_key,
    matches_unsloth_key,
    ollama_loaded_keys,
    run_lms,
    unsloth_headers,
    unsloth_loaded_keys,
    validate_model_key,
)

_RECLAMATION_DELAY_SEC = 0.5
_POLL_INTERVAL_SEC = 0.25
_SUBPROCESS_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class ModelLifecycleManager:
    """Ensures that never more than one model occupies inference memory."""

    def __init__(self, config: Settings | None = None) -> None:
        self.config = config or settings
        # One lock for every mutating lifecycle operation, including verification.
        self._lock = asyncio.Lock()
        # Unsloth Studio is optional; fail closed once observed active on the host.
        self._unsloth_active = False

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        base_url: str | None = None,
        headers: dict[str, str] | None = None,
        timeout_sec: float = 5.0,
    ) -> Any:
        url = base_url or self.config.ollama_base_url
        async with httpx.AsyncClient(
            base_url=url, headers=headers, timeout=timeout_sec
        ) as client:
            response = await client.request(method, path, json=payload)
            response.raise_for_status()
            if not response.content:
                return {}
            try:
                return response.json()
            except ValueError:
                return {}

    async def _ollama_loaded_keys(self) -> set[str] | None:
        """Return resident keys, or None when Ollama state cannot be determined."""
        try:
            return ollama_loaded_keys(await self._request("GET", "/api/ps"))
        except (httpx.HTTPError, ValueError, OSError):
            return None

    async def _lmstudio_loaded_keys(self) -> set[str] | None:
        """Return resident keys, or None when LM Studio state cannot be determined."""
        try:
            output = await run_lms("ps", "--json")
            return lmstudio_loaded_keys(decode_cli_json(output))
        except (OSError, RuntimeError, asyncio.TimeoutError, ValueError):
            pass
        try:
            payload = await self._request(
                "GET",
                "/api/v0/models",
                base_url=self.config.lmstudio_base_url,
            )
            return lmstudio_loaded_keys(payload, loaded_only=True)
        except (httpx.HTTPError, ValueError, OSError):
            return None

    async def _unsloth_loaded_keys(self) -> set[str] | None:
        """Return resident Unsloth keys, or None when Unsloth is unreachable."""
        headers = unsloth_headers(self.config)
        keys: set[str] | None = None
        try:
            payload = await self._request(
                "GET",
                "/v1/models",
                base_url=self.config.unsloth_base_url,
                headers=headers,
            )
            self._unsloth_active = True
            keys = unsloth_loaded_keys(payload)
        except (httpx.HTTPError, ValueError, OSError):
            pass
        try:
            status_payload = await self._request(
                "GET",
                "/api/inference/status",
                base_url=self.config.unsloth_base_url,
                headers=headers,
                timeout_sec=3.0,
            )
            if isinstance(status_payload, Mapping):
                self._unsloth_active = True
                if keys is None:
                    keys = set()
                for item in status_payload.get("loaded") or ():
                    if isinstance(item, str) and item.strip():
                        keys.add(item.strip())
                active = status_payload.get("active_model")
                if isinstance(active, str) and active.strip():
                    keys.add(active.strip())
        except (httpx.HTTPError, ValueError, OSError):
            pass
        return keys

    async def get_loaded_models(self) -> LifecycleStatus:
        """Report which models are resident; unknown provider state is not clean."""
        ollama, lmstudio, unsloth = await asyncio.gather(
            self._ollama_loaded_keys(),
            self._lmstudio_loaded_keys(),
            self._unsloth_loaded_keys(),
        )
        unreachable: list[str] = []
        if ollama is None:
            unreachable.append("ollama")
        if lmstudio is None:
            unreachable.append("lmstudio")
        if unsloth is None and self._unsloth_active:
            unreachable.append("unsloth")
        return LifecycleStatus(
            loaded_ollama=sorted(ollama or set()),
            loaded_lmstudio=sorted(lmstudio or set()),
            loaded_unsloth=sorted(unsloth or set()),
            unreachable_providers=unreachable,
            clean=not unreachable and not ollama and not lmstudio and not unsloth,
        )

    async def _run_ollama_cli(self, *args: str) -> bool:
        """Run an ollama CLI command as a fallback when the HTTP API fails."""
        try:
            process = await asyncio.create_subprocess_exec(
                self.config.ollama_cli_path,
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                creationflags=_SUBPROCESS_FLAGS,
            )
            try:
                _stdout, _stderr = await asyncio.wait_for(
                    process.communicate(), timeout=10
                )
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
                return False
            return process.returncode == 0
        except OSError:
            return False

    async def _unload_ollama_once(self, model_key: str) -> None:
        """Ask Ollama to release one model, with a CLI fallback."""
        try:
            await self._request(
                "POST",
                "/api/generate",
                {"model": model_key, "prompt": "", "keep_alive": 0},
                timeout_sec=10.0,
            )
            return
        except (httpx.HTTPError, ValueError, OSError):
            pass
        if not await self._run_ollama_cli("stop", validate_model_key(model_key)):
            raise RuntimeError(f"Ollama CLI failed to stop {model_key}")

    async def _unload_unsloth_once(self, model_key: str) -> None:
        """Ask Unsloth Studio to unload an active model from inference memory."""
        headers = unsloth_headers(self.config)
        candidates: list[str] = []
        try:
            loaded_now = await self._unsloth_loaded_keys() or set()
        except (httpx.HTTPError, ValueError, OSError):
            loaded_now = set()
        for key in sorted(loaded_now):
            if matches_unsloth_key(key, model_key) and key not in candidates:
                candidates.append(key)
        short = model_key.rsplit("/", 1)[-1]
        for fallback in (short, model_key):
            if fallback and fallback not in candidates:
                candidates.append(fallback)
        payloads: list[dict[str, str]] = [{"model_path": c} for c in candidates]
        payloads.append({"model": model_key})
        payloads.append({})
        for payload in payloads:
            try:
                await self._request(
                    "POST",
                    "/api/inference/unload",
                    payload,
                    base_url=self.config.unsloth_base_url,
                    headers=headers,
                    timeout_sec=10.0,
                )
                return
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (404, 405):
                    return
                if exc.response.status_code == 422:
                    continue
                raise RuntimeError(
                    f"Unsloth Studio failed to unload {model_key}: {exc}"
                ) from exc
            except (httpx.HTTPError, ValueError, OSError) as exc:
                raise RuntimeError(
                    f"Unsloth Studio failed to unload {model_key}: {exc}"
                ) from exc

    async def _resolve_unsloth_load_spec(
        self, model_key: str
    ) -> tuple[str, str | None]:
        """Resolve local ref: handle and GGUF quant variant for Unsloth /load."""
        headers = unsloth_headers(self.config)
        gguf_variant: str | None = None
        target_path = model_key
        if ":" in model_key and "/" not in model_key and not model_key.startswith("ref:"):
            parts = model_key.rsplit(":", 1)
            if parts[1].upper().startswith(("Q", "IQ", "F", "BF", "UD-")):
                gguf_variant = parts[1]
        try:
            models_payload = await self._request(
                "GET",
                "/v1/models",
                base_url=self.config.unsloth_base_url,
                headers=headers,
                timeout_sec=3.0,
            )
            entries = (
                models_payload.get("data")
                if isinstance(models_payload, Mapping)
                else None
            ) or ()
            for entry in entries:
                if not isinstance(entry, Mapping):
                    continue
                eid = str(entry.get("id") or "")
                disp = str(entry.get("display_name") or "")
                if matches_unsloth_key(eid, model_key) or (
                    disp and matches_unsloth_key(disp, model_key)
                ):
                    quant = entry.get("quant")
                    if isinstance(quant, str) and quant.strip():
                        gguf_variant = quant.strip()
                        break
        except (httpx.HTTPError, ValueError, OSError):
            pass

        try:
            local_payload = await self._request(
                "GET",
                "/api/hub/local",
                base_url=self.config.unsloth_base_url,
                headers=headers,
                timeout_sec=5.0,
            )
            rows = (
                local_payload.get("models")
                if isinstance(local_payload, Mapping)
                else None
            ) or ()
            best_load_id: str | None = None
            best_rank = -1
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                if row.get("partial") is True:
                    continue
                load_id = str(row.get("load_id") or "").strip()
                if not load_id:
                    continue
                row_keys = [
                    str(row.get("model_id") or "").strip(),
                    str(row.get("id") or "").strip(),
                    str(row.get("display_name") or "").strip(),
                    load_id,
                ]
                if not any(k and matches_unsloth_key(k, model_key) for k in row_keys):
                    continue
                caps = row.get("capabilities")
                can_chat = isinstance(caps, Mapping) and caps.get("can_chat") is True
                source = str(row.get("source") or "")
                rank = (4 if can_chat else 0) + (2 if load_id.startswith("ref:") else 0) + (
                    1 if source in {"lmstudio", "ollama", "custom"} else 0
                )
                if rank > best_rank:
                    best_rank = rank
                    best_load_id = load_id
            if best_load_id:
                target_path = best_load_id
        except (httpx.HTTPError, ValueError, OSError):
            pass

        return target_path, gguf_variant

    async def _force_unload(self, status: LifecycleStatus) -> None:
        for key in status.loaded_ollama:
            await self._unload_ollama_once(key)
        for key in status.loaded_unsloth:
            await self._unload_unsloth_once(key)
        # Clear LM Studio even if its loaded-model report is stale, but do not
        # issue commands to a provider whose state is unknown: fail closed via
        # the reported status instead of assuming the memory is clean.
        if "lmstudio" in status.unreachable_providers:
            return
        try:
            await run_lms("unload", "--all")
        except FileNotFoundError:
            # Missing lms CLI (e.g., Docker or Ollama/Unsloth-only hosts) is
            # acceptable only when LM Studio reports zero resident models.
            if status.loaded_lmstudio:
                raise

    async def unload_all(self, timeout_sec: float = 30.0) -> None:
        """Unload every model from both providers and verify memory is freed."""
        async with self._lock:
            await self._unload_all_locked(timeout_sec)

    async def _unload_all_locked(self, timeout_sec: float = 30.0) -> None:
        """Internal unload; the caller must hold ``self._lock``."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_sec

        initial = await self.get_loaded_models()
        await self._force_unload(initial)

        while True:
            status = await self.get_loaded_models()
            if (
                not status.loaded_ollama
                and not status.loaded_lmstudio
                and not status.loaded_unsloth
            ):
                break
            if loop.time() >= deadline:
                raise RuntimeError(
                    "Models could not be unloaded within "
                    f"{timeout_sec:.1f}s: ollama={status.loaded_ollama}, "
                    f"lmstudio={status.loaded_lmstudio}, "
                    f"unsloth={status.loaded_unsloth}"
                )
            await asyncio.sleep(_POLL_INTERVAL_SEC)
            await self._force_unload(status)

        # Give the OS and GPUs a moment to reclaim freed memory.
        await asyncio.sleep(_RECLAMATION_DELAY_SEC)

    async def load_model(
        self,
        provider: ProviderType,
        model_key: str,
        timeout_sec: float = 120.0,
    ) -> float:
        """Load exactly one model after unloading everything else; return elapsed ms."""
        async with self._lock:
            return await self._load_model_locked(provider, model_key, timeout_sec)

    async def _load_model_locked(
        self,
        provider: ProviderType,
        model_key: str,
        timeout_sec: float,
    ) -> float:
        """Internal load; the caller must hold ``self._lock``."""
        await self._unload_all_locked()

        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout_sec
        started = time.perf_counter()
        if provider == "ollama":
            try:
                await self._request(
                    "POST",
                    "/api/generate",
                    {
                        "model": model_key,
                        "prompt": "",
                        "keep_alive": "10m",
                        "stream": False,
                    },
                    timeout_sec=min(timeout_sec, 30.0),
                )
            except httpx.HTTPStatusError as exc:
                # Decision-only System 1 models reject /api/generate; warm them
                # through Ollama's System 1 endpoint instead.
                if exc.response.status_code != 400:
                    raise RuntimeError(
                        f"Failed to load Ollama model {model_key}: {exc}"
                    ) from exc
                try:
                    await self._request(
                        "POST",
                        "/v1/systemone",
                        {
                            "model": model_key,
                            "state": "warmup",
                            "questions": {
                                "ready": {
                                    "type": "noul",
                                    "instructions": "Is the model ready?",
                                }
                            },
                        },
                        timeout_sec=min(timeout_sec, 60.0),
                    )
                except (httpx.HTTPError, ValueError, OSError) as sys_exc:
                    raise RuntimeError(
                        f"Failed to load Ollama decision model {model_key}: {sys_exc}"
                    ) from sys_exc
            except (httpx.HTTPError, ValueError, OSError) as exc:
                raise RuntimeError(
                    f"Failed to load Ollama model {model_key}: {exc}"
                ) from exc
            while model_key not in (await self._ollama_loaded_keys() or set()):
                if loop.time() >= deadline:
                    raise RuntimeError(
                        f"Ollama model {model_key} was not loaded within "
                        f"{timeout_sec:.1f}s"
                    )
                await asyncio.sleep(_POLL_INTERVAL_SEC)
        elif provider == "lmstudio":
            server_ready = False
            try:
                await self._request(
                    "GET",
                    "/v1/models",
                    base_url=self.config.lmstudio_base_url,
                    timeout_sec=2.0,
                )
                server_ready = True
            except (httpx.HTTPError, ValueError, OSError):
                pass
            if not server_ready:
                try:
                    server_status = await run_lms("server", "status")
                except (OSError, RuntimeError, asyncio.TimeoutError):
                    server_status = ""
                if not any(
                    word in server_status.lower() for word in ("running", "started")
                ):
                    await run_lms("server", "start")
            await run_lms(
                "load", validate_model_key(model_key), "-y", timeout_sec=timeout_sec
            )
            while not any(
                matches_loaded_key(key, model_key)
                for key in (await self._lmstudio_loaded_keys() or set())
            ):
                if loop.time() >= deadline:
                    raise RuntimeError(
                        f"LM Studio model {model_key} was not loaded within "
                        f"{timeout_sec:.1f}s"
                    )
                await asyncio.sleep(_POLL_INTERVAL_SEC)
        elif provider == "unsloth":
            self._unsloth_active = True
            headers = unsloth_headers(self.config)
            target_path, gguf_variant = await self._resolve_unsloth_load_spec(model_key)
            load_payload: dict[str, Any] = {
                "model_path": target_path,
                "use_saved_settings": True,
            }
            if gguf_variant:
                load_payload["gguf_variant"] = gguf_variant
            loaded_via_chat = False
            try:
                load_response = await self._request(
                    "POST",
                    "/api/inference/load",
                    load_payload,
                    base_url=self.config.unsloth_base_url,
                    headers=headers,
                    timeout_sec=min(timeout_sec, 90.0),
                )
                if isinstance(load_response, Mapping) and "_deferred_error" in load_response:
                    deferred = load_response["_deferred_error"]
                    detail = (
                        deferred.get("detail")
                        if isinstance(deferred, Mapping)
                        else str(deferred)
                    )
                    raise RuntimeError(
                        f"Failed to load Unsloth model {model_key}: {detail}"
                    )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (404, 405):
                    raise RuntimeError(
                        f"Failed to load Unsloth model {model_key}: {exc}"
                    ) from exc
                try:
                    await self._request(
                        "POST",
                        "/v1/chat/completions",
                        {
                            "model": model_key,
                            "messages": [{"role": "user", "content": "ping"}],
                            "max_tokens": 1,
                            "stream": False,
                        },
                        base_url=self.config.unsloth_base_url,
                        headers=headers,
                        timeout_sec=min(timeout_sec, 60.0),
                    )
                    loaded_via_chat = True
                except (httpx.HTTPError, ValueError, OSError) as chat_exc:
                    raise RuntimeError(
                        f"Failed to load Unsloth model {model_key}: {chat_exc}"
                    ) from chat_exc
            except (httpx.HTTPError, ValueError, OSError) as exc:
                raise RuntimeError(
                    f"Failed to load Unsloth model {model_key}: {exc}"
                ) from exc

            if loaded_via_chat:
                return round((time.perf_counter() - started) * 1000.0, 2)

            while True:
                loaded_keys = await self._unsloth_loaded_keys()
                if loaded_keys and any(
                    matches_unsloth_key(key, model_key) for key in loaded_keys
                ):
                    break
                if loop.time() >= deadline:
                    raise RuntimeError(
                        f"Unsloth model {model_key} was not loaded within "
                        f"{timeout_sec:.1f}s"
                    )
                await asyncio.sleep(_POLL_INTERVAL_SEC)
        else:
            raise ValueError(f"Unsupported provider: {provider}")

        return round((time.perf_counter() - started) * 1000.0, 2)

    async def unload_model(self, provider: ProviderType, model_key: str) -> None:
        """Unload one specific model and verify it is no longer resident."""
        async with self._lock:
            await self._unload_model_locked(provider, model_key)

    async def _unload_model_locked(self, provider: ProviderType, model_key: str) -> None:
        """Internal single-model unload; the caller must hold ``self._lock``."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 30.0
        if provider == "ollama":
            await self._unload_ollama_once(model_key)
            while model_key in (await self._ollama_loaded_keys() or set()):
                if loop.time() >= deadline:
                    raise RuntimeError(f"Ollama model {model_key} is still loaded")
                await asyncio.sleep(_POLL_INTERVAL_SEC)
        elif provider == "lmstudio":
            await run_lms("unload", validate_model_key(model_key))
            while any(
                matches_loaded_key(key, model_key)
                for key in (await self._lmstudio_loaded_keys() or set())
            ):
                if loop.time() >= deadline:
                    raise RuntimeError(f"LM Studio model {model_key} is still loaded")
                await asyncio.sleep(_POLL_INTERVAL_SEC)
        elif provider == "unsloth":
            await self._unload_unsloth_once(model_key)
            while any(
                matches_unsloth_key(key, model_key)
                for key in (await self._unsloth_loaded_keys() or set())
            ):
                if loop.time() >= deadline:
                    raise RuntimeError(f"Unsloth model {model_key} is still loaded")
                await asyncio.sleep(_POLL_INTERVAL_SEC)
        else:
            raise ValueError(f"Unsupported provider: {provider}")


lifecycle_manager = ModelLifecycleManager()
