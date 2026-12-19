"""Any OpenAI-compatible /chat/completions endpoint.

Covers OpenAI, OpenRouter, Ollama, LM Studio, vLLM, llama.cpp server, etc.
Only the standard library is used; there is no vendor SDK to audit.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator

from .base import ProviderError, check_url, post_json, post_stream, read_key


class OpenAICompatProvider:
    def __init__(
        self,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        key_env: str | None = "OPENAI_API_KEY",
        json_mode: bool = False,
        allow_insecure: bool = False,
        timeout: float = 60.0,
        name: str = "openai-compatible",
    ) -> None:
        check_url(base_url, allow_insecure)
        self.model, self.base_url, self.key_env = model, base_url.rstrip("/"), key_env
        self.json_mode, self.timeout, self.name = json_mode, timeout, name

    def _request(self, system: str, user_text: str, image: bytes | None, media_type: str, stream: bool):
        content: list[dict] = [{"type": "text", "text": user_text}]
        if image:
            b64 = base64.b64encode(image).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{b64}"}})
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "temperature": 0,
        }
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        if stream:
            body["stream"] = True
        headers = {}
        key = read_key(self.key_env)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        return f"{self.base_url}/chat/completions", headers, body

    def decide(self, system: str, user_text: str, image: bytes | None, media_type: str = "image/png") -> str:
        url, headers, body = self._request(system, user_text, image, media_type, False)
        data = post_json(url, headers, body, self.timeout)
        try:
            msg = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("unexpected response shape from provider") from None
        if isinstance(msg, list):
            msg = "".join(p.get("text", "") for p in msg if isinstance(p, dict))
        if not isinstance(msg, str):
            raise ProviderError("provider returned no text")
        return msg

    def stream(self, system: str, user_text: str, image: bytes | None, media_type: str = "image/png") -> Iterator[str]:
        url, headers, body = self._request(system, user_text, image, media_type, True)
        for ev in post_stream(url, headers, body, min(self.timeout, 30.0)):
            try:
                delta = ev["choices"][0]["delta"].get("content")
            except (KeyError, IndexError, TypeError, AttributeError):
                if isinstance(ev, dict) and "error" in ev:
                    raise ProviderError("provider reported an error mid-stream") from None
                continue
            if isinstance(delta, str) and delta:
                yield delta
