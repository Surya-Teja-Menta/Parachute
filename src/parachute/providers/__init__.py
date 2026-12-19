from __future__ import annotations

from .anthropic import AnthropicProvider
from .base import Provider, ProviderError
from .openai_compat import OpenAICompatProvider
from .scripted import ScriptedProvider

PRESETS = {
    "openai": dict(base_url="https://api.openai.com/v1", key_env="OPENAI_API_KEY"),
    "openrouter": dict(base_url="https://openrouter.ai/api/v1", key_env="OPENROUTER_API_KEY"),
    "ollama": dict(base_url="http://localhost:11434/v1", key_env=None),
    "lmstudio": dict(base_url="http://localhost:1234/v1", key_env=None),
}


def make_provider(
    spec: str,
    model: str | None = None,
    base_url: str | None = None,
    key_env: str | None = None,
    allow_insecure: bool = False,
) -> Provider:
    """Build a provider from a short spec such as ``openai``, ``anthropic``,
    ``ollama`` or ``scripted:replies.json``. A model name is always required for
    real providers: model names go stale, so none is hard-coded."""
    if spec.startswith("scripted:"):
        return ScriptedProvider.from_file(spec.split(":", 1)[1])
    if not model:
        raise ProviderError("--model is required")
    if spec == "anthropic":
        return AnthropicProvider(
            model, base_url or "https://api.anthropic.com", key_env or "ANTHROPIC_API_KEY", allow_insecure
        )
    if spec in PRESETS or spec == "openai-compatible":
        p = PRESETS.get(spec, {})
        return OpenAICompatProvider(
            model,
            base_url=base_url or p.get("base_url") or "",
            key_env=key_env if key_env is not None else p.get("key_env"),
            allow_insecure=allow_insecure,
        )
    raise ProviderError(f"unknown provider {spec!r}")


__all__ = ["Provider", "ProviderError", "make_provider", "ScriptedProvider", "OpenAICompatProvider", "AnthropicProvider"]
