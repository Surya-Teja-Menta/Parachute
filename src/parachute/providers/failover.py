"""High availability: an ordered chain of providers with a circuit breaker.

If your first-choice model is down, slow or rate-limited, the next one answers.
A provider that keeps failing is skipped for a cooldown instead of being retried
(and waited on) every step. The chain is never *fully* unavailable: if every
breaker is open, the one that opened longest ago is tried anyway.

Privacy note: failing over sends the screenshot to the next provider in the
list. Only list providers you are willing to show your screen to.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator

from .base import Provider, ProviderError


class FailoverProvider:
    def __init__(
        self,
        chain: list[tuple[str, Provider]],
        threshold: int = 2,
        cooldown: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not chain:
            raise ProviderError("empty provider chain")
        self.chain = chain
        self.threshold, self.cooldown, self._clock = threshold, cooldown, clock
        self._fails = {n: 0 for n, _ in chain}
        self._opened: dict[str, float] = {}
        self.last_used = ""
        self.name = "failover(" + ",".join(n for n, _ in chain) + ")"

    # -- breaker -----------------------------------------------------------
    def _is_open(self, name: str) -> bool:
        t = self._opened.get(name)
        return t is not None and self._clock() - t < self.cooldown

    def _record_ok(self, name: str) -> None:
        self._fails[name] = 0
        self._opened.pop(name, None)

    def _record_fail(self, name: str) -> None:
        self._fails[name] += 1
        if self._fails[name] >= self.threshold:
            self._opened[name] = self._clock()  # (re)open; a failed half-open probe re-arms the cooldown

    def order(self) -> list[tuple[str, Provider]]:
        live = [(n, p) for n, p in self.chain if not self._is_open(n)]
        if live:
            return live
        # everything is cooling down: try the one that opened longest ago rather than give up
        by_age = sorted(self.chain, key=lambda c: self._opened.get(c[0], 0.0))
        return by_age

    def state(self) -> dict[str, str]:
        return {n: ("open" if self._is_open(n) else "closed") for n, _ in self.chain}

    # -- calls -------------------------------------------------------------
    def decide(self, system: str, user_text: str, image: bytes | None, media_type: str = "image/png") -> str:
        errors = []
        for name, p in self.order():
            try:
                out = p.decide(system, user_text, image, media_type)
            except ProviderError as e:
                self._record_fail(name)
                errors.append(f"{name}: {e}")
                continue
            self._record_ok(name)
            self.last_used = name
            return out
        raise ProviderError("all providers failed: " + " | ".join(errors))

    def stream(self, system: str, user_text: str, image: bytes | None, media_type: str = "image/png") -> Iterator[str]:
        errors = []
        for name, p in self.order():
            it = p.stream(system, user_text, image, media_type)
            try:
                first = next(it)  # failover is only possible before the first chunk
            except StopIteration:
                self._record_fail(name)
                errors.append(f"{name}: empty reply")
                continue
            except ProviderError as e:
                self._record_fail(name)
                errors.append(f"{name}: {e}")
                continue
            self.last_used = name
            try:
                yield first
                yield from it
            except ProviderError:
                self._record_fail(name)  # mid-stream: cannot be replayed, but the next step will skip it
                raise
            self._record_ok(name)
            return
        raise ProviderError("all providers failed: " + " | ".join(errors))
