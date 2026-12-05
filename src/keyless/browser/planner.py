"""PlannerFn adapter bridging VoiceBrowserAgent to the configured LLM endpoint."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError

from keyless.browser.agent import AgentAction, PlannerFn

_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)


@dataclass(frozen=True)
class ProviderEndpoint:
    """Connection details for the browser planner's chat completions call."""

    kind: Literal["ollama", "openai_compat"]
    model: str
    base_url: str
    api_key: str = ""
    timeout_sec: float = 35.0


def _extract_json_payload(raw_text: str) -> str:
    """Strip reasoning tags and markdown code fences to isolate the JSON object."""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    m_fence = _CODE_FENCE_RE.search(cleaned)
    if m_fence:
        cleaned = m_fence.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _post_json(
    url: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    timeout_sec: float,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _call_ollama_sync(
    ep: ProviderEndpoint,
    system_prompt: str,
    user_prompt: str,
    image_bytes: bytes | None,
    schema: dict[str, Any],
) -> str:
    url = f"{ep.base_url}/api/chat"
    user_msg: dict[str, Any] = {"role": "user", "content": user_prompt}
    if image_bytes:
        user_msg["images"] = [base64.b64encode(image_bytes).decode("ascii")]

    payload: dict[str, Any] = {
        "model": ep.model,
        "stream": False,
        "think": False,
        "format": schema,
        "keep_alive": -1,
        "options": {"temperature": 0.0, "num_predict": 320, "draft_num_predict": 0},
        "messages": [
            {"role": "system", "content": system_prompt},
            user_msg,
        ],
    }
    data = _post_json(url, payload, {"Content-Type": "application/json"}, ep.timeout_sec)
    return str(data.get("message", {}).get("content", ""))


def _call_openai_compat_sync(
    ep: ProviderEndpoint,
    system_prompt: str,
    user_prompt: str,
    image_bytes: bytes | None,
    schema: dict[str, Any],
) -> str:
    url = (
        ep.base_url
        if ep.base_url.endswith("/chat/completions")
        else f"{ep.base_url}/chat/completions"
    )

    if image_bytes:
        b64 = base64.b64encode(image_bytes).decode("ascii")
        user_content: Any = [
            {"type": "text", "text": user_prompt},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]
    else:
        user_content = user_prompt

    headers = {"Content-Type": "application/json"}
    if ep.api_key:
        headers["Authorization"] = f"Bearer {ep.api_key}"

    base_payload: dict[str, Any] = {
        "model": ep.model,
        "temperature": 0.0,
        "max_tokens": 320,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content},
        ],
    }

    # Try strict json_schema first; fall back to json_object for OpenAI-compat servers that reject strict schemas
    strict_payload = {
        **base_payload,
        "response_format": {
            "type": "json_schema",
            "json_schema": {
                "name": "browser_agent_action",
                "strict": True,
                "schema": schema,
            },
        },
    }
    try:
        data = _post_json(url, strict_payload, headers, ep.timeout_sec)
    except urllib.error.HTTPError as exc:
        if exc.code not in (400, 422):
            raise
        fallback_payload = {**base_payload, "response_format": {"type": "json_object"}}
        data = _post_json(url, fallback_payload, headers, ep.timeout_sec)

    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError(f"Empty choices returned from {url}")
    content = choices[0].get("message", {}).get("content", "")
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return str(content)


def build_browser_planner(
    text_provider: ProviderEndpoint,
    vision_provider: ProviderEndpoint | None = None,
) -> PlannerFn:
    """Create an async `PlannerFn` backed by the configured chat-completions endpoint.

    Pass `vision_provider` (e.g. local Ollama `gemma4:e4b`) if `text_provider` is text-only
    so `inspect_visual` steps automatically route to a vision-capable model.
    """
    vision_endpoint = vision_provider if vision_provider is not None else text_provider
    schema = AgentAction.model_json_schema()

    async def _invoke(
        endpoint: ProviderEndpoint,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None,
    ) -> str:
        call = _call_ollama_sync if endpoint.kind == "ollama" else _call_openai_compat_sync
        return await asyncio.to_thread(call, endpoint, system_prompt, user_prompt, image_bytes, schema)

    async def plan(system_prompt: str, user_prompt: str, image_bytes: bytes | None) -> AgentAction:
        endpoint = vision_endpoint if image_bytes is not None else text_provider
        raw = await _invoke(endpoint, system_prompt, user_prompt, image_bytes)

        try:
            return AgentAction.model_validate_json(_extract_json_payload(raw))
        except ValidationError as first_err:
            # One-shot self-repair pass if the model returned malformed or missing fields
            repair_prompt = (
                f"{user_prompt}\n\n"
                f"Your previous JSON was invalid ({first_err.errors()[0]['msg']}). "
                "Return ONLY valid JSON matching the AgentAction schema."
            )
            raw_retry = await _invoke(endpoint, system_prompt, repair_prompt, image_bytes)
            try:
                return AgentAction.model_validate_json(_extract_json_payload(raw_retry))
            except ValidationError:
                return AgentAction(
                    thought="Planner failed to produce valid JSON twice.",
                    tool="done",
                    text="I had trouble reading the page. Please try rephrasing that.",
                )

    return plan
