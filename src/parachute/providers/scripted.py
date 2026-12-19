"""A provider that plays back fixed replies. For tests, demos and red-teaming.

``ScriptedProvider`` lets a test play the part of a *compromised* model that
obediently follows an injected instruction, which is exactly the case the
policy layer has to survive.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from .base import ProviderError


class ScriptedProvider:
    def __init__(self, replies: list[str | dict] | Callable[[str, bytes | None], str]) -> None:
        self._fn = replies if callable(replies) else None
        self._queue = [] if self._fn else [r if isinstance(r, str) else json.dumps(r) for r in replies]
        self.seen: list[tuple[str, bytes | None]] = []

    @classmethod
    def from_file(cls, path: str) -> ScriptedProvider:
        try:
            data = json.loads(Path(path).read_text())
        except (OSError, json.JSONDecodeError) as e:
            raise ProviderError(f"cannot read scripted replies from {path}: {type(e).__name__}") from None
        if not isinstance(data, list):
            raise ProviderError("scripted file must contain a JSON list of replies")
        return cls(data)

    def decide(self, system: str, user_text: str, png: bytes | None) -> str:
        self.seen.append((user_text, png))
        if self._fn:
            return self._fn(user_text, png)
        if not self._queue:
            return json.dumps({"actions": [{"kind": "done"}], "done": True, "say": "script exhausted"})
        return self._queue.pop(0)
