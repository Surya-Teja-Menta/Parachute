from __future__ import annotations

from dataclasses import dataclass

from .anthropic import AnthropicProvider
from .base import Provider, ProviderError
from .failover import FailoverProvider
from .openai_compat import OpenAICompatProvider
from .scripted import ScriptedProvider

PRESETS = {
    "openai": dict(base_url="https://api.openai.com/v1", key_env="OPENAI_API_KEY"),
    "openrouter": dict(base_url="https://openrouter.ai/api/v1", key_env="OPENROUTER_API_KEY"),
    "ollama": dict(base_url="http://localhost:11434/v1", key_env=None),
    "lmstudio": dict(base_url="http://localhost:1234/v1", key_env=None),
}


@dataclass(frozen=True)
class ProviderSpec:
    name: str  # openai | anthropic | openrouter | ollama | lmstudio | openai-compatible | scripted:FILE
    model: str | None = None
    base_url: str | None = None
    key_env: str | None = None


def parse_chain(text: str, default_model: str | None = None, base_url: str | None = None,
                key_env: str | None = None) -> list[ProviderSpec]:
    """``anthropic=MODEL,openai=MODEL,ollama=MODEL`` -> ordered specs.

    A bare name uses ``default_model``. ``base_url``/``key_env`` apply only when a
    single provider is given (a chain needs per-provider settings: use the config file).
    """
    items = [x.strip() for x in text.split(",") if x.strip()]
    if not items:
        raise ProviderError("empty provider list")
    out = []
    for it in items:
        if it.startswith("scripted:"):
            out.append(ProviderSpec(it))
            continue
        name, _, model = it.partition("=")
        out.append(ProviderSpec(name, model or default_model,
                                base_url if len(items) == 1 else None,
                                key_env if len(items) == 1 else None))
    return out


def make_one(spec: ProviderSpec, allow_insecure: bool = False) -> Provider:
    if spec.name.startswith("scripted:"):
        return ScriptedProvider.from_file(spec.name.split(":", 1)[1])
    if not spec.model:
        raise ProviderError(f"--model is required for provider {spec.name!r} (model names go stale, so none is built in)")
    if spec.name == "anthropic":
        return AnthropicProvider(
            spec.model, spec.base_url or "https://api.anthropic.com", spec.key_env or "ANTHROPIC_API_KEY",
            allow_insecure, name="anthropic",
        )
    if spec.name in PRESETS or spec.name == "openai-compatible":
        p = PRESETS.get(spec.name, {})
        return OpenAICompatProvider(
            spec.model,
            base_url=spec.base_url or p.get("base_url") or "",
            key_env=spec.key_env if spec.key_env is not None else p.get("key_env"),
            allow_insecure=allow_insecure, name=spec.name,
        )
    raise ProviderError(f"unknown provider {spec.name!r}")


def build_provider(specs: list[ProviderSpec], allow_insecure: bool = False) -> Provider:
    """One spec -> that provider. Several -> a failover chain in the given order."""
    provs = [(s.name.split(":")[0] if s.name.startswith("scripted") else s.name, make_one(s, allow_insecure)) for s in specs]
    if len(provs) == 1:
        return provs[0][1]
    # disambiguate repeated names so breaker state is per entry
    seen: dict[str, int] = {}
    named = []
    for n, p in provs:
        seen[n] = seen.get(n, 0) + 1
        named.append((n if seen[n] == 1 else f"{n}#{seen[n]}", p))
    return FailoverProvider(named)


def make_provider(spec: str, model: str | None = None, base_url: str | None = None, key_env: str | None = None,
                  allow_insecure: bool = False) -> Provider:
    """Backwards-compatible entry point: ``spec`` may be a comma-separated chain."""
    return build_provider(parse_chain(spec, model, base_url, key_env), allow_insecure)


__all__ = [
    "AnthropicProvider", "FailoverProvider", "OpenAICompatProvider", "Provider", "ProviderError",
    "ProviderSpec", "ScriptedProvider", "build_provider", "make_one", "make_provider", "parse_chain",
]
