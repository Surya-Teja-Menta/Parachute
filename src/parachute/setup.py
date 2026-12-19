"""``parachute init``: find what is already on this machine and write a working config."""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable

from .providers import PRESETS
from .providers.base import read_key

ORDER = ("anthropic", "openai", "openrouter", "ollama", "lmstudio")


def _get(url: str, headers: dict[str, str], timeout: float = 2.0) -> dict | None:
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - scheme checked by caller
            return json.loads(r.read(2_000_000))
    except Exception:
        return None


def detect(env: dict[str, str] | None = None, probe: Callable[[str, dict], dict | None] = _get) -> list[str]:
    """Providers that look usable right now, best first. Cloud ones need a key; local ones must answer."""
    env = os.environ if env is None else env
    found = []
    if env.get("ANTHROPIC_API_KEY"):
        found.append("anthropic")
    if env.get("OPENAI_API_KEY"):
        found.append("openai")
    if env.get("OPENROUTER_API_KEY"):
        found.append("openrouter")
    if probe("http://localhost:11434/api/tags", {}):
        found.append("ollama")
    if probe("http://localhost:1234/v1/models", {}):
        found.append("lmstudio")
    return [p for p in ORDER if p in found]


def list_models(name: str, probe: Callable[[str, dict], dict | None] = _get) -> list[str]:
    if name == "anthropic":
        key = read_key("ANTHROPIC_API_KEY") or ""
        d = probe("https://api.anthropic.com/v1/models", {"x-api-key": key, "anthropic-version": "2023-06-01"})
    else:
        p = PRESETS[name]
        key = read_key(p["key_env"]) if p.get("key_env") else None
        d = probe(p["base_url"].rstrip("/") + "/models", {"Authorization": f"Bearer {key}"} if key else {})
    try:
        return sorted(str(m["id"]) for m in (d or {}).get("data", []))
    except (KeyError, TypeError):
        return []
