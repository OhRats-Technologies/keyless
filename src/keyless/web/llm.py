"""LLM/ACP provider settings: cached probes, model pinning, and OS keychain API keys."""

from __future__ import annotations

import threading
from dataclasses import asdict
from typing import Any

from keyless.config.schema import AppConfig
from keyless.models.providers.catalog import provider_options, provider_summary
from keyless.models.providers.secrets import set_secret


class LlmMixin:
    def _llm_options_lock(self, preset_id: str) -> threading.Lock:
        with self._lock:
            return self._llm_options_locks.setdefault(preset_id, threading.Lock())

    def llm_providers_summary(self) -> dict[str, Any]:
        return provider_summary(AppConfig.load(self.paths.settings_path))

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
        """Probe available models and reasoning effort levels for the selected provider."""
        if not force:
            cached = self._llm_options_cache.get(preset_id)
            if cached is not None:
                return dict(cached)
        with self._llm_options_lock(preset_id):
            if not force:
                cached = self._llm_options_cache.get(preset_id)
                if cached is not None:
                    return dict(cached)
            return self._probe_llm_options(preset_id)

    def _probe_llm_options(self, preset_id: str) -> dict[str, Any]:
        config = AppConfig.load(self.paths.settings_path)
        result = provider_options(preset_id, config)
        if not result["error"]:
            self._llm_options_cache[preset_id] = result
        return result

    def configure_llm(
        self,
        *,
        model: str | None = None,
        reasoning_effort: str | None = None,
        preset: str | None = None,
        api_key: str | None = None,
    ) -> dict[str, Any]:
        cfg = AppConfig.load(self.paths.settings_path)
        if preset is not None and str(preset).strip():
            cfg.llm_preset = str(preset).strip()
        prov = cfg.llm_provider if cfg.llm_provider != "auto" else cfg.llm_backend
        if model is not None:
            clean = str(model).strip()
            if prov == "water":
                cfg.water_model = clean or cfg.water_model
            elif prov == "ollama":
                cfg.ollama_model = clean or cfg.ollama_model
            elif prov == "gemini":
                cfg.gemini_model = clean or cfg.gemini_model
            else:
                cfg.llm_model = clean
        if reasoning_effort is not None:
            cfg.llm_reasoning_effort = str(reasoning_effort).strip() or "low"
        if api_key is not None:
            secret_id = "gemini" if prov == "gemini" else (cfg.llm_preset or "openai")
            set_secret(secret_id, str(api_key).strip())
            self._llm_options_cache.pop(prov, None)
            self._llm_options_cache.pop(secret_id, None)
        cfg.save(self.paths.settings_path)
        out = self.llm_providers_summary()
        out["config"] = asdict(cfg)
        return out
