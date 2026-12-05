"""ACP provider adapter: one warm agent process per provider instance."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

from keyless.models.providers.acp_client import (
    AcpAuthRequired,
    AcpClient,
    AcpError,
)
from keyless.models.providers.acp_registry import (
    AcpAgentSpec,
    resolve_agent_binary,
    resolve_agent_spec,
)
from keyless.models.providers.base import (
    BaseProvider,
    ProviderCapabilities,
    ProviderState,
    ProviderStatus,
)

logger = logging.getLogger(__name__)

__all__ = ["AcpProvider"]


class AcpProvider(BaseProvider):
    """Text-only ACP agent; one warm process is kept per provider instance."""

    def __init__(
        self,
        spec: AcpAgentSpec,
        *,
        model: str = "",
        reasoning_effort: str = "",
        timeout: float = 180.0,
        cwd: Path | None = None,
    ) -> None:
        self.spec = spec
        self.id = f"acp:{spec.id}"
        self.display_name = f"{spec.name} (ACP)"
        self.model = (model or "").strip() or "agent-default"
        self.reasoning_effort = (reasoning_effort or "").strip()
        self.timeout = timeout
        self._cwd = cwd
        self._client: AcpClient | None = None
        self._session_configured = False
        self.capabilities = ProviderCapabilities(
            text=True,
            json_mode=False,
            image_input=False,
            streaming=True,
            latency_class="slow",
            local=False,
        )

    @classmethod
    def for_agent(
        cls,
        agent_id: str,
        *,
        model: str = "",
        reasoning_effort: str = "",
        timeout: float = 180.0,
    ) -> AcpProvider:
        """Look up a published agent spec and build its provider."""
        return cls(
            resolve_agent_spec(agent_id),
            model=model,
            reasoning_effort=reasoning_effort,
            timeout=timeout,
        )

    def _ensure_client(self) -> AcpClient:
        if self._client is None or not self._client.alive:
            if self._client is not None:
                self._client.close()
            if not self.spec.command:
                raise AcpError("No launch command is published for this agent.")
            self._client = AcpClient(self.spec.command, timeout=self.timeout, cwd=self._cwd)
            self._client.initialize()
            self._session_configured = False
        return self._client

    def _apply_session_preferences(self, client: AcpClient) -> None:
        if self._session_configured:
            return
        if not client.has_session:
            client.new_session()
        opts = client.config_options
        if self.model and self.model != "agent-default":
            model_opt = next(
                (o for o in opts if o.get("category") == "model" or o.get("id") == "model"),
                None,
            )
            if model_opt is not None:
                try:
                    client.set_config_option(str(model_opt["id"]), self.model)
                except Exception as exc:
                    logger.warning("Could not set ACP model %r: %s", self.model, exc)
        if self.reasoning_effort and self.reasoning_effort != "default":
            eff_opt = next(
                (
                    o
                    for o in opts
                    if o.get("category") == "thought_level"
                    or o.get("id") in ("thought_level", "effort", "reasoning_effort")
                ),
                None,
            )
            if eff_opt is not None:
                allowed = {
                    str(x.get("value"))
                    for x in (eff_opt.get("options") or [])
                    if isinstance(x, dict)
                }
                if not allowed or self.reasoning_effort in allowed:
                    try:
                        client.set_config_option(str(eff_opt["id"]), self.reasoning_effort)
                    except Exception as exc:
                        logger.warning(
                            "Could not set ACP reasoning effort %r: %s",
                            self.reasoning_effort,
                            exc,
                        )
        self._session_configured = True

    def status(self) -> ProviderStatus:
        if not self.spec.command:
            return ProviderStatus(
                ProviderState.NOT_INSTALLED,
                "No launch command is published for this agent.",
                model=self.model,
            )
        if resolve_agent_binary(self.spec.command[0]) is None:
            return ProviderStatus(
                ProviderState.NOT_INSTALLED,
                self.spec.install_hint or f"{self.spec.command[0]} is not on PATH.",
                model=self.model,
            )
        try:
            client = self._ensure_client()
            if not client.initialized:
                client.initialize()
            client.new_session()
            self.capabilities = ProviderCapabilities(
                text=True,
                json_mode=False,
                image_input=client.image_input,
                streaming=True,
                latency_class="slow",
                local=False,
            )
            return ProviderStatus(
                ProviderState.READY,
                "Agent initialized in an empty workspace; permissions are rejected.",
                model=self.model,
                auth_methods=client.auth_methods,
            )
        except AcpAuthRequired as exc:
            return ProviderStatus(
                ProviderState.NEEDS_AUTH,
                f"Sign in with the agent's own CLI. {exc}",
                model=self.model,
                auth_methods=self._client.auth_methods if self._client else (),
            )
        except FileNotFoundError:
            return ProviderStatus(
                ProviderState.NOT_INSTALLED,
                f"{self.spec.command[0]} is not on PATH.",
                model=self.model,
            )
        except Exception as exc:
            detail = self._client.stderr_tail(2) if self._client else ""
            return ProviderStatus(
                ProviderState.UNREACHABLE,
                f"Agent failed: {exc} {detail}".strip(),
                model=self.model,
            )

    def complete(
        self,
        system: str,
        user: str,
        *,
        json: bool = False,
        images: Sequence[bytes] = (),
    ) -> str:
        if json:
            user = f"{user}\n\nRespond with valid JSON only."
        combined = f"System instructions:\n{system}\n\nUser request:\n{user}"
        client = self._ensure_client()
        self._apply_session_preferences(client)
        return client.prompt(combined, images=images)

    def warm(self) -> None:
        try:
            client = self._ensure_client()
            client.new_session()
            self._apply_session_preferences(client)
        except Exception as exc:
            logger.info("ACP warm-up failed: %s", exc)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
