"""Any OpenAI-compatible /chat/completions endpoint.

Covers OpenAI, OpenRouter, Ollama, LM Studio, vLLM, llama.cpp server, etc.
Only the standard library is used; there is no vendor SDK to audit.
"""

from __future__ import annotations

import base64

from .base import ProviderError, check_url, post_json, read_key


class OpenAICompatProvider:
    def __init__(
        self,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        key_env: str | None = "OPENAI_API_KEY",
        json_mode: bool = False,
        allow_insecure: bool = False,
        timeout: float = 60.0,
    ) -> None:
        check_url(base_url, allow_insecure)
        self.model, self.base_url, self.key_env = model, base_url.rstrip("/"), key_env
        self.json_mode, self.timeout = json_mode, timeout

    def decide(self, system: str, user_text: str, png: bytes | None) -> str:
        content: list[dict] = [{"type": "text", "text": user_text}]
        if png:
            b64 = base64.b64encode(png).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "temperature": 0,
        }
        if self.json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {}
        key = read_key(self.key_env)
        if key:
            headers["Authorization"] = f"Bearer {key}"
        data = post_json(f"{self.base_url}/chat/completions", headers, body, self.timeout)
        try:
            msg = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("unexpected response shape from provider") from None
        if isinstance(msg, list):
            msg = "".join(p.get("text", "") for p in msg if isinstance(p, dict))
        if not isinstance(msg, str):
            raise ProviderError("provider returned no text")
        return msg
