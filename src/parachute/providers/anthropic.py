"""Anthropic Messages API over plain HTTPS."""

from __future__ import annotations

import base64
from collections.abc import Iterator

from .base import ProviderError, check_url, post_json, post_stream, read_key


class AnthropicProvider:
    def __init__(
        self,
        model: str,
        base_url: str = "https://api.anthropic.com",
        key_env: str = "ANTHROPIC_API_KEY",
        allow_insecure: bool = False,
        timeout: float = 60.0,
        max_tokens: int = 1024,
        name: str = "anthropic",
    ) -> None:
        check_url(base_url, allow_insecure)
        self.model, self.base_url, self.key_env = model, base_url.rstrip("/"), key_env
        self.timeout, self.max_tokens, self.name = timeout, max_tokens, name

    def _request(self, system: str, user_text: str, image: bytes | None, media_type: str, stream: bool):
        content: list[dict] = []
        if image:
            content.append(
                {"type": "image", "source": {"type": "base64", "media_type": media_type, "data": base64.b64encode(image).decode()}}
            )
        content.append({"type": "text", "text": user_text})
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            # the long, unchanging instructions are marked cacheable so repeat steps are cheaper and faster
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": content}],
        }
        if stream:
            body["stream"] = True
        headers = {"x-api-key": read_key(self.key_env) or "", "anthropic-version": "2023-06-01"}
        return f"{self.base_url}/v1/messages", headers, body

    def decide(self, system: str, user_text: str, image: bytes | None, media_type: str = "image/png") -> str:
        url, headers, body = self._request(system, user_text, image, media_type, False)
        data = post_json(url, headers, body, self.timeout)
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError, AttributeError):
            raise ProviderError("unexpected response shape from provider") from None

    def stream(self, system: str, user_text: str, image: bytes | None, media_type: str = "image/png") -> Iterator[str]:
        url, headers, body = self._request(system, user_text, image, media_type, True)
        for ev in post_stream(url, headers, body, min(self.timeout, 30.0)):
            t = ev.get("type") if isinstance(ev, dict) else None
            if t == "error":
                raise ProviderError("provider reported an error mid-stream")
            if t == "content_block_delta":
                d = ev.get("delta") or {}
                if d.get("type") == "text_delta" and d.get("text"):
                    yield d["text"]
