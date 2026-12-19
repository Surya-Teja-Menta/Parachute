"""``parachute bench``: where does a step's time go, and what does streaming buy?

The model is SIMULATED (fixed time-to-first-token and per-action generation
time), so the numbers isolate Parachute's own overhead and the effect of acting
while the model is still writing. They say nothing about any real model's speed.
"""

from __future__ import annotations

import json
import statistics
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

from .agent import Agent, AgentConfig
from .audit import AuditLog
from .backends.base import Backend
from .confirm import DenyAll
from .policy import Policy, PolicyConfig, Scope
from .stop import StopController


class SlowInput:
    """Wraps a backend so each action takes ``exec_s`` to perform, like a real click, drag or page load."""

    def __init__(self, inner: Backend, exec_s: float) -> None:
        self._inner, self._exec = inner, exec_s

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if name in ("move", "click", "drag", "scroll", "key") and callable(attr):
            def slow(*a, **k):
                time.sleep(self._exec)
                return attr(*a, **k)
            return slow
        return attr


class SimModel:
    """Writes ``n`` actions: first token after ``ttft`` s, then ``gen`` s per action."""

    name = "simulated"

    def __init__(self, ttft: float, gen: float, n: int, stream: bool) -> None:
        self.ttft, self.gen, self.n = ttft, gen, n
        if not stream:
            self.stream = None  # type: ignore[assignment]  # hides the method so the agent falls back to decide()
        self.calls = 0

    def _acts(self) -> list[str]:
        return [json.dumps({"kind": "move", "x": 10 + i, "y": 10 + i, "why": "user", "evidence": "bench"}) for i in range(self.n)]

    def stream(self, system, user_text, image, media_type="image/png") -> Iterator[str]:  # noqa: F811
        """Chunks become available on the model's own clock, like a server writing while we act.

        A chunk is only waited for if it is not already there, so time the agent
        spends performing an action overlaps with the model still generating.
        """
        self.calls += 1
        if self.calls > 1:
            yield '{"actions": [{"kind": "done"}]}'
            return
        t0 = time.monotonic()

        def until(due: float) -> None:
            time.sleep(max(0.0, t0 + due - time.monotonic()))

        until(self.ttft)
        yield '{"actions": ['
        for i, a in enumerate(self._acts()):
            until(self.ttft + self.gen * (i + 1))
            yield a + ("," if i < self.n - 1 else "")
        yield "]}"

    def decide(self, system, user_text, image, media_type="image/png") -> str:
        self.calls += 1
        if self.calls > 1:
            return '{"actions": [{"kind": "done"}]}'
        time.sleep(self.ttft + self.gen * self.n)
        return '{"actions": [' + ",".join(self._acts()) + "]}"


def _one(backend: Backend, stream: bool, ttft: float, gen: float, n: int, fmt: str, exec_s: float) -> dict:
    backend = SlowInput(backend, exec_s)
    with tempfile.TemporaryDirectory() as d:
        audit = AuditLog(Path(d) / "a.jsonl")
        model = SimModel(ttft, gen, n, stream)
        pol = Policy(PolicyConfig(mode="guarded", scope=Scope(())), secrets=[])
        ag = Agent(backend, model, pol, DenyAll(), audit, StopController(None),
                   AgentConfig(max_steps=3, settle=0.0, frame_format=fmt))
        t0 = time.monotonic()
        ag.run("bench")
        total = time.monotonic() - t0
        first = None
        rows = [json.loads(x) for x in (Path(d) / "a.jsonl").read_text().splitlines()]
        for r in rows:
            if r["kind"] == "step_timing" and r["data"].get("model_first_action_ms") is not None:
                first = r["data"]
                break
        return {"total": total, "t": first or {}, "model_time": ttft + gen * n}


def run_bench(backend: Backend, ttft_ms: int = 800, gen_ms: int = 400, actions: int = 4, runs: int = 5, fmt: str = "jpeg", exec_ms: int = 250) -> str:
    ttft, gen = ttft_ms / 1000, gen_ms / 1000
    res = {}
    for label, stream in (("streaming", True), ("wait-for-full-reply", False)):
        res[label] = [_one(backend, stream, ttft, gen, actions, fmt, exec_ms / 1000) for _ in range(runs)]
    lines = [
        f"simulated model: first token {ttft_ms} ms, {gen_ms} ms to write each action, {actions} actions/step; each action takes {exec_ms} ms to perform; {runs} runs, frame {fmt}",
        f"{'mode':<22}{'first action starts (ms)':>22}{'step total (ms)':>18}{'capture+encode (ms)':>22}",
    ]
    for label, rows in res.items():
        t = [r["t"] for r in rows if r["t"]]

        def med(k, t=t):
            return statistics.median(x.get(k) or 0 for x in t)

        first = med("model_first_action_ms")
        # first-action time as seen from the start of the step: capture + encode + time to the first action
        lines.append(f"{label:<22}{first + med('capture_ms') + med('encode_ms'):>26.0f}{med('step_total_ms'):>18.0f}"
                     f"{med('capture_ms') + med('encode_ms'):>22.0f}")
    def med_of(label, key):
        return statistics.median(r["t"].get(key, 0) for r in res[label])

    f_s, f_w = med_of("streaming", "model_first_action_ms"), med_of("wait-for-full-reply", "model_first_action_ms")
    t_s, t_w = med_of("streaming", "step_total_ms"), med_of("wait-for-full-reply", "step_total_ms")
    lines.append(f"streaming: first action starts {f_w - f_s:.0f} ms sooner; the whole step finishes {t_w - t_s:.0f} ms sooner "
                 "(acting overlaps the model still writing). Both numbers shrink to zero for a one-action reply.")
    return "\n".join(lines)
