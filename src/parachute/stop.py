"""The kill switch.

Skydive's own help text admits that after you take over "some actions may
continue". Parachute makes a narrower, testable promise:

    Once a stop is requested, no further *primitive* input is injected, and a
    typing action emits at most ``chunk`` more characters.

Sources of a stop request:
  * SIGINT / SIGTERM
  * a sentinel file (``parachute stop`` creates it; bind that command to a
    global hotkey in your desktop environment)
  * probes, e.g. "the pointer is not where the agent left it" (human takeover)
"""

from __future__ import annotations

import signal
import threading
from collections.abc import Callable
from pathlib import Path

Probe = Callable[[], str | None]


class StopController:
    def __init__(self, sentinel: str | Path | None = None) -> None:
        self._ev = threading.Event()
        self._reason: str | None = None
        self._lock = threading.Lock()
        self._probes: list[Probe] = []
        self.sentinel = Path(sentinel) if sentinel else None

    def request(self, reason: str) -> None:
        with self._lock:
            if self._reason is None:
                self._reason = reason
        self._ev.set()

    def add_probe(self, probe: Probe) -> None:
        self._probes.append(probe)

    def check(self) -> bool:
        """True if the run must stop. Cheap enough to call before every primitive."""
        if self._ev.is_set():
            return True
        if self.sentinel is not None and self.sentinel.exists():
            self.request("stop file present")
            return True
        for p in self._probes:
            try:
                r = p()
            except Exception as e:  # a broken probe must stop the run, not be ignored
                r = f"stop probe failed: {type(e).__name__}"
            if r:
                self.request(r)
                return True
        return False

    @property
    def reason(self) -> str:
        return self._reason or ""

    def clear_sentinel(self) -> None:
        if self.sentinel is not None:
            try:
                self.sentinel.unlink()
            except FileNotFoundError:
                pass

    def install_signals(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return

        def handler(signum, _frame):  # pragma: no cover - exercised via subprocess
            self.request(f"signal {signal.Signals(signum).name}")

        signal.signal(signal.SIGINT, handler)
        signal.signal(signal.SIGTERM, handler)
