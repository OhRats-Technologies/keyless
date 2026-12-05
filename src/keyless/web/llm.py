"""LLM/ACP provider detection, selection, model probes, and configuration."""

from __future__ import annotations

import os
import socket
import threading
from dataclasses import asdict
from typing import Any
from urllib.parse import urlparse

from keyless.config.schema import AppConfig


class LlmMixin:
    def _llm_options_lock(self, preset_id: str) -> threading.Lock:
        with self._lock:
            return self._llm_options_locks.setdefault(preset_id, threading.Lock())

    def llm_providers_summary(self) -> dict[str, Any]:
        from keyless.models.providers.acp_registry import resolve_agent_binary

        cfg = AppConfig.load(self.paths.settings_path)

        def _reachable(host: str, port: int) -> bool:
            try:
                with socket.create_connection((host, port), timeout=0.12):
                    return True
            except OSError:
                return False

        ollama_up = _reachable("127.0.0.1", 11434) or resolve_agent_binary("ollama") is not None
        lmstudio_up = _reachable("127.0.0.1", 1234)

        compat_kind = "Cloud API"
        compat_ready = bool(os.environ.get("OPENAI_API_KEY") or os.environ.get("OPENROUTER_API_KEY"))
        try:
            from keyless.models.providers.presets import get_preset

            preset_obj = get_preset(cfg.llm_preset or "openai")
            if preset_obj.local:
                compat_kind = "Local LLM"
                parsed = urlparse(preset_obj.base_url)
                host = parsed.hostname or "127.0.0.1"
                port = parsed.port or (443 if parsed.scheme == "https" else 80)
                compat_ready = _reachable(host, port)
        except Exception:
            pass

        has_npx = resolve_agent_binary("npx") is not None
        candidates = [
            {
                "id": "acp:opencode",
                "name": "OpenCode",
                "kind": "ACP Agent",
                "description": "Open-source terminal coding agent via ACP",
                "ready": resolve_agent_binary("opencode") is not None,
                "patch": {"llm_provider": "acp", "llm_backend": "acp", "acp_agent_id": "opencode"},
            },
            {
                "id": "acp:claude-acp",
                "name": "Claude Code",
                "kind": "ACP Agent",
                "description": "Anthropic Claude via ACP adapter",
                "ready": resolve_agent_binary("claude") is not None or has_npx,
                "patch": {"llm_provider": "acp", "llm_backend": "acp", "acp_agent_id": "claude-acp"},
            },
            {
                "id": "acp:codex-acp",
                "name": "Codex",
                "kind": "ACP Agent",
                "description": "OpenAI Codex via ACP adapter",
                "ready": resolve_agent_binary("codex") is not None or has_npx,
                "patch": {"llm_provider": "acp", "llm_backend": "acp", "acp_agent_id": "codex-acp"},
            },
            {
                "id": "ollama",
                "name": "Ollama (Local)",
                "kind": "Local LLM",
                "description": f"Offline local inference ({cfg.ollama_model})",
                "ready": ollama_up,
                "patch": {"llm_provider": "ollama", "llm_backend": "ollama"},
            },
            {
                "id": "lmstudio",
                "name": "LM Studio (Local)",
                "kind": "Local LLM",
                "description": (
                    f"Local server on :1234 ({cfg.llm_model})"
                    if cfg.llm_preset == "lmstudio" and cfg.llm_model
                    else "Local server on 127.0.0.1:1234"
                ),
                "ready": lmstudio_up,
                "patch": {
                    "llm_provider": "openai_compat",
                    "llm_backend": "openai_compat",
                    "llm_preset": "lmstudio",
                },
            },
            {
                "id": "gemini",
                "name": "Gemini API",
                "kind": "Cloud API",
                "description": f"Direct Google API ({cfg.gemini_model})",
                "ready": bool(os.environ.get("GEMINI_API_KEY")),
                "patch": {"llm_provider": "gemini", "llm_backend": "gemini", "llm_preset": "gemini"},
            },
            {
                "id": "openai_compat",
                "name": "OpenAI / Custom API",
                "kind": compat_kind,
                "description": f"OpenAI-compatible endpoint ({cfg.llm_preset})",
                "ready": compat_ready,
                "patch": {"llm_provider": "openai_compat", "llm_backend": "openai_compat"},
            },
        ]

        active_id = "auto"
        prov = cfg.llm_provider if cfg.llm_provider != "auto" else cfg.llm_backend
        if prov == "acp":
            active_id = f"acp:{cfg.acp_agent_id}"
        elif prov == "openai_compat" and cfg.llm_preset == "lmstudio":
            active_id = "lmstudio"
        elif prov in ("ollama", "gemini", "openai_compat"):
            active_id = prov

        recommended = next((c["id"] for c in candidates if c["ready"]), "ollama")
        active_model = (
            cfg.ollama_model if active_id == "ollama"
            else cfg.gemini_model if active_id == "gemini"
            else (cfg.llm_model or "")
        )
        return {
            "active_id": active_id,
            "active_model": active_model,
            "active_effort": cfg.llm_reasoning_effort or "low",
            "recommended_id": recommended,
            "providers": candidates,
        }

    def select_llm_provider(self, preset_id: str) -> dict[str, Any]:
        summary = self.llm_providers_summary()
        target_id = summary["recommended_id"] if preset_id == "auto" else preset_id
        match = next((p for p in summary["providers"] if p["id"] == target_id), None)
        if match is None:
            raise ValueError(f"Unknown LLM preset: {preset_id}")
        cfg = AppConfig.load(self.paths.settings_path)
        for key, value in match["patch"].items():
            setattr(cfg, key, value)
        cfg.save(self.paths.settings_path)
        out = self.llm_providers_summary()
        out["config"] = asdict(cfg)
        return out

    def llm_provider_options(self, preset_id: str, *, force: bool = False) -> dict[str, Any]:
        """Probe available models and reasoning effort levels for the selected provider.

        Always returns a JSON-serialisable options document; probe failures
        land in ``error`` with empty option lists, never as a raised exception.
        Concurrent requests for the same preset share one probe.
        """
        if not force:
            cached = self._llm_options_cache.get(preset_id)
            if cached is not None:
                return dict(cached)
        with self._llm_options_lock(preset_id):
            # Another request may have completed the probe while we waited.
            if not force:
                cached = self._llm_options_cache.get(preset_id)
                if cached is not None:
                    return dict(cached)
            return self._probe_llm_options(preset_id)

    def _probe_llm_options(self, preset_id: str) -> dict[str, Any]:
        models: list[dict[str, str]] = []
        efforts: list[dict[str, str]] = []
        current_model = ""
        current_effort = ""
        error = ""

        if preset_id.startswith("acp:"):
            agent_id = preset_id.split(":", 1)[1]
            try:
                from keyless.models.providers.acp import AcpClient
                from keyless.models.providers.acp_registry import OFFLINE_AGENTS, resolve_agent_binary

                spec = next((s for s in OFFLINE_AGENTS if s.id == agent_id), None)
                if spec is None or not spec.command:
                    error = f"Unknown ACP agent {agent_id}"
                elif resolve_agent_binary(spec.command[0]) is None:
                    error = f"{spec.command[0]} is not installed on this machine."
                else:
                    client = AcpClient(spec.command, timeout=12.0)
                    try:
                        client.start()
                        client.initialize()
                        client.new_session()
                        for co in client.config_options:
                            cid = str(co.get("id", ""))
                            cat = str(co.get("category", ""))
                            raw_opts = [o for o in (co.get("options") or []) if isinstance(o, dict)]
                            if cat == "model" or cid == "model":
                                current_model = str(co.get("currentValue", ""))
                                models = [
                                    {"value": str(o.get("value", "")), "name": str(o.get("name", o.get("value", "")))}
                                    for o in raw_opts
                                    if o.get("value")
                                ]
                            elif cat == "thought_level" or cid in ("thought_level", "effort", "reasoning_effort"):
                                current_effort = str(co.get("currentValue", ""))
                                efforts = [
                                    {"value": str(o.get("value", "")), "name": str(o.get("name", o.get("value", "")))}
                                    for o in raw_opts
                                    if o.get("value")
                                ]
                        if not models and client.available_models:
                            models = [
                                {"value": str(m.get("modelId", "")), "name": str(m.get("name", m.get("modelId", "")))}
                                for m in client.available_models
                                if m.get("modelId")
                            ]
                    finally:
                        client.close()
            except Exception as exc:
                error = str(exc)
        elif preset_id == "ollama":
            try:
                from keyless.models.providers.ollama import OllamaProvider

                cfg = AppConfig.load(self.paths.settings_path)
                st = OllamaProvider(cfg.ollama_model).status()
                models = [{"value": str(m), "name": str(m)} for m in list(st.extra.get("models") or [])]
                current_model = cfg.ollama_model
            except Exception as exc:
                error = str(exc)
        elif preset_id == "lmstudio":
            cfg = AppConfig.load(self.paths.settings_path)
            current_model = cfg.llm_model
            try:
                import httpx
                from keyless.models.providers.presets import get_preset

                preset_obj = get_preset("lmstudio")
                resp = httpx.get(f"{preset_obj.base_url.rstrip('/')}/models", timeout=2.0)
                if resp.status_code == 200:
                    models = _openai_model_list(resp.json())
                else:
                    error = f"LM Studio returned HTTP {resp.status_code}"
            except Exception as exc:
                error = f"LM Studio not reachable on 127.0.0.1:1234 ({exc})"
        elif preset_id == "gemini":
            models = [
                {"value": "gemini-2.5-flash", "name": "Gemini 2.5 Flash"},
                {"value": "gemini-2.5-pro", "name": "Gemini 2.5 Pro"},
            ]
            current_model = AppConfig.load(self.paths.settings_path).gemini_model
        else:
            cfg = AppConfig.load(self.paths.settings_path)
            current_model = cfg.llm_model
            fetched: list[dict[str, str]] = []
            try:
                import httpx
                from keyless.models.providers.presets import get_preset

                preset_obj = get_preset(cfg.llm_preset or "openai")
                if preset_obj.local:
                    resp = httpx.get(f"{preset_obj.base_url.rstrip('/')}/models", timeout=2.0)
                    if resp.status_code == 200:
                        fetched = _openai_model_list(resp.json())
            except Exception as exc:
                error = str(exc)
            models = fetched or [
                {"value": "gpt-4.1-mini", "name": "GPT-4.1 mini"},
                {"value": "gpt-4.1", "name": "GPT-4.1"},
            ]

        if not efforts:
            efforts = [
                {"value": "low", "name": "Low (Fast)"},
                {"value": "medium", "name": "Medium"},
                {"value": "high", "name": "High"},
            ]

        result = {
            "id": preset_id,
            "models": models,
            "current_model": current_model,
            "efforts": efforts,
            "current_effort": current_effort,
            "error": error,
        }
        if not error:
            self._llm_options_cache[preset_id] = result
        return result

    def configure_llm(
        self,
        *,
        model: str | None = None,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        cfg = AppConfig.load(self.paths.settings_path)
        prov = cfg.llm_provider if cfg.llm_provider != "auto" else cfg.llm_backend
        if model is not None:
            clean = str(model).strip()
            if prov == "ollama":
                cfg.ollama_model = clean or cfg.ollama_model
            elif prov == "gemini":
                cfg.gemini_model = clean or cfg.gemini_model
            else:
                cfg.llm_model = clean
        if reasoning_effort is not None:
            cfg.llm_reasoning_effort = str(reasoning_effort).strip() or "low"
        cfg.save(self.paths.settings_path)
        out = self.llm_providers_summary()
        out["config"] = asdict(cfg)
        return out


def _openai_model_list(payload: Any) -> list[dict[str, str]]:
    return [
        {"value": str(item["id"]), "name": str(item["id"])}
        for item in (payload.get("data") or [])
        if isinstance(item, dict) and item.get("id")
    ]
