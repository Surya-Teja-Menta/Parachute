"""Anthropic Messages API over plain HTTPS."""

from __future__ import annotations

import base64

from .base import ProviderError, check_url, post_json, read_key


class AnthropicProvider:
    def __init__(
        self,
        model: str,
        base_url: str = "https://api.anthropic.com",
        key_env: str = "ANTHROPIC_API_KEY",
        allow_insecure: bool = False,
        timeout: float = 60.0,
        max_tokens: int = 1024,
    ) -> None:
        check_url(base_url, allow_insecure)
        self.model, self.base_url, self.key_env = model, base_url.rstrip("/"), key_env
        self.timeout, self.max_tokens = timeout, max_tokens

    def decide(self, system: str, user_text: str, png: bytes | None) -> str:
        content: list[dict] = []
        if png:
            content.append(
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(png).decode()}}
            )
        content.append({"type": "text", "text": user_text})
        body = {
            "model": self.model,
            "max_tokens": self.max_tokens,
            "system": system,
            "messages": [{"role": "user", "content": content}],
        }
        headers = {"x-api-key": read_key(self.key_env) or "", "anthropic-version": "2023-06-01"}
        data = post_json(f"{self.base_url}/v1/messages", headers, body, self.timeout)
        try:
            return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
        except (KeyError, TypeError, AttributeError):
            raise ProviderError("unexpected response shape from provider") from None
