from __future__ import annotations

import asyncio
import json
import os
import re
import ssl
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urlparse

import httpx

from app.config import settings


def _extract_json_block(text: str) -> Optional[dict]:
    if not text:
        return None
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I | re.M)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None
    return None


def _project_root() -> Path:
    # backend/app/adapters/llm.py -> repo root
    return Path(__file__).resolve().parents[3]


def discover_local_gguf_model() -> Optional[str]:
    """Find the configured instruct GGUF model (or auto-discover a Qwen instruct GGUF)."""
    if settings.llm_model_path:
        p = Path(settings.llm_model_path)
        if not p.is_absolute():
            p = _project_root() / p
        if p.exists():
            return str(p)

    # 1) Project-managed models/ directory (e.g. qwen2.5-3b-instruct-q4_k_m.gguf)
    local_models = _project_root() / "models"
    if local_models.exists():
        ggufs = sorted(local_models.rglob("*.gguf"))
        for g in ggufs:
            if "instruct" in g.name.lower() or "qwen" in g.name.lower():
                return str(g)
        if ggufs:
            return str(ggufs[0])

    # 2) Any Qwen instruct/chat GGUF under D:\ecogpt\models (never accidentally load rewriter/humanizer!)
    ecogpt_models = Path(r"D:\ecogpt\models")
    if ecogpt_models.exists():
        for g in sorted(ecogpt_models.rglob("*.gguf")):
            nm = g.name.lower()
            if ("qwen" in nm and "instruct" in nm) or ("chat" in nm and "rewriter" not in nm and "humanizer" not in nm):
                return str(g)

    return None


class LocalLLMManager:
    """Manages on-demand loading & idle auto-unloading of local llama-server (port 8090)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._last_used_ts: float = 0.0
        self._loading: bool = False
        self._model_file: Optional[str] = None
        self._last_error: str = ""
        self._reaper_started = False

    def _port(self) -> int:
        parsed = urlparse(settings.llm_base_url or "http://127.0.0.1:8090/v1")
        return parsed.port or 8090

    def _host(self) -> str:
        parsed = urlparse(settings.llm_base_url or "http://127.0.0.1:8090/v1")
        return parsed.hostname or "127.0.0.1"

    def _ensure_reaper(self) -> None:
        if self._reaper_started:
            return
        self._reaper_started = True
        t = threading.Thread(target=self._reaper_loop, daemon=True, name="dmie-llm-idle-reaper")
        t.start()

    def _reaper_loop(self) -> None:
        while True:
            time.sleep(10)
            with self._lock:
                if self._proc is None:
                    continue
                if self._proc.poll() is not None:
                    self._proc = None
                    continue
                idle = time.time() - self._last_used_ts
                if idle >= max(30, settings.llm_idle_unload_seconds):
                    self._stop_proc_locked()

    def _stop_proc_locked(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            except Exception:
                pass
            self._proc = None

    def is_managed_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def status_snapshot(self, reachable: bool = False) -> Dict[str, Any]:
        model_file = self._model_file or discover_local_gguf_model()
        with self._lock:
            running = self._proc is not None and self._proc.poll() is None
            last_used = self._last_used_ts
            loading = self._loading
            err = self._last_error

        idle_limit = max(30, settings.llm_idle_unload_seconds)
        secs_left = None
        if running and last_used > 0:
            secs_left = max(0, int(idle_limit - (time.time() - last_used)))

        if loading:
            state = "loading"
        elif running or reachable:
            state = "loaded"
        elif model_file and Path(settings.llm_server_bin).exists():
            state = "idle_unloaded"
        else:
            state = "unavailable"

        return {
            "llm_state": state,
            "llm_model_file": Path(model_file).name if model_file else None,
            "llm_model_path": model_file,
            "llm_auto_manage": settings.llm_auto_manage,
            "llm_managed_running": running,
            "llm_idle_unload_seconds": idle_limit,
            "llm_seconds_until_unload": secs_left,
            "llm_last_error": err,
        }

    def touch(self) -> None:
        with self._lock:
            self._last_used_ts = time.time()

    def unload(self) -> bool:
        with self._lock:
            was_running = self._proc is not None and self._proc.poll() is None
            self._stop_proc_locked()
            return was_running

    async def ensure_started(self) -> bool:
        """Return True when local OpenAI endpoint is ready (auto-starting llama-server if configured)."""
        if not settings.llm_enabled:
            return False

        # Already reachable (external or already started)?
        if await self._probe_models():
            self.touch()
            return True

        if not settings.llm_auto_manage:
            return False

        server_bin = Path(settings.llm_server_bin)
        model_path = discover_local_gguf_model()
        if not server_bin.exists() or not model_path:
            with self._lock:
                self._last_error = (
                    "Missing llama-server.exe" if not server_bin.exists() else "No compatible instruct GGUF found in models/"
                )
            return False

        self._ensure_reaper()
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                already_launching = True
            else:
                already_launching = False
                self._loading = True
                self._last_error = ""
                self._model_file = model_path
                log_dir = _project_root() / "logs"
                log_dir.mkdir(parents=True, exist_ok=True)
                log_file = open(log_dir / "llm.log", "a", encoding="utf-8")
                cmd = [
                    str(server_bin),
                    "-m",
                    model_path,
                    "--host",
                    self._host(),
                    "--port",
                    str(self._port()),
                    "-c",
                    str(settings.llm_context_size),
                    "-ngl",
                    str(settings.llm_gpu_layers),
                    "--jinja",
                ]
                creationflags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
                try:
                    self._proc = subprocess.Popen(
                        cmd,
                        stdout=log_file,
                        stderr=subprocess.STDOUT,
                        creationflags=creationflags,
                    )
                    self._last_used_ts = time.time()
                except Exception as exc:
                    self._loading = False
                    self._last_error = f"{type(exc).__name__}: {exc}"
                    return False

        # Wait up to 45s for llama-server /v1/models to respond ready
        deadline = time.time() + 45
        try:
            while time.time() < deadline:
                if await self._probe_models():
                    self.touch()
                    return True
                if not self.is_managed_running():
                    break
                await asyncio.sleep(0.8)
            if not already_launching:
                with self._lock:
                    self._last_error = "llama-server exited or timed out while loading model (check logs/llm.log)"
            return False
        finally:
            with self._lock:
                self._loading = False

    async def _probe_models(self) -> bool:
        if not settings.llm_base_url:
            return False
        base = settings.llm_base_url.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                r = await client.get(f"{base}/models")
                return r.status_code == 200
        except Exception:
            return False


class LLMAdapter:
    """OpenAI-compatible LLM adapter with on-demand local llama-server lifecycle + idle unload."""

    def __init__(self) -> None:
        self.manager = LocalLLMManager()

    async def check_local_reachable(self) -> bool:
        if not settings.llm_enabled:
            return False
        return await self.manager._probe_models()

    def status_snapshot(self, reachable: bool = False) -> Dict[str, Any]:
        return self.manager.status_snapshot(reachable=reachable)

    def unload_local(self) -> bool:
        return self.manager.unload()

    async def _call_chat_completion(
        self,
        base_url: str,
        api_key: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.0,
        max_tokens: int = 900,
    ) -> Optional[str]:
        url = f"{base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        async with httpx.AsyncClient(
            timeout=settings.llm_timeout_seconds,
            verify=ssl.create_default_context(),
        ) as client:
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code != 200:
                return None
            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                return None
            return (choices[0].get("message") or {}).get("content")

    async def extract_json(
        self,
        system_prompt: str,
        user_prompt: str,
    ) -> Tuple[Optional[Dict[str, Any]], str]:
        """Returns (parsed_json_or_none, method_used)."""
        if settings.llm_enabled:
            ready = await self.manager.ensure_started()
            if ready:
                try:
                    content = await self._call_chat_completion(
                        base_url=settings.llm_base_url,
                        api_key=settings.llm_api_key,
                        model=settings.llm_model,
                        system_prompt=system_prompt,
                        user_prompt=user_prompt,
                    )
                    self.manager.touch()
                    parsed = _extract_json_block(content or "")
                    if parsed is not None:
                        return parsed, "llm_local"
                except Exception:
                    pass

        if settings.openrouter_api_key:
            try:
                content = await self._call_chat_completion(
                    base_url="https://openrouter.ai/api/v1",
                    api_key=settings.openrouter_api_key,
                    model=settings.openrouter_model,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                )
                parsed = _extract_json_block(content or "")
                if parsed is not None:
                    return parsed, "llm_openrouter"
            except Exception:
                pass

        return None, "heuristic"


llm_adapter = LLMAdapter()
