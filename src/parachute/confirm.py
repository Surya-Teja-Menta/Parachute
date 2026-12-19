"""Asking the human.

The prompt shows ground truth the model cannot forge: the real active window,
the policy's reasons, and a crop of the screen around where the pointer will
land. Reading the model's own description of a click is not a safe way to
approve it.
"""

from __future__ import annotations

import os
import select
import sys
import tempfile
from dataclasses import dataclass
from typing import Protocol

from .actions import Action
from .policy import Decision


@dataclass
class ConfirmRequest:
    action: Action
    decision: Decision
    window: str
    crop_png: bytes | None = None


class Confirmer(Protocol):
    def ask(self, req: ConfirmRequest) -> bool: ...


class DenyAll:
    """Used whenever nobody can be asked (no TTY). Fail closed."""

    def ask(self, req: ConfirmRequest) -> bool:
        return False


class ScriptedConfirmer:
    """For tests: answers from a list, then denies."""

    def __init__(self, answers: list[bool]) -> None:
        self.answers = list(answers)
        self.requests: list[ConfirmRequest] = []

    def ask(self, req: ConfirmRequest) -> bool:
        self.requests.append(req)
        return self.answers.pop(0) if self.answers else False


class TTYConfirmer:
    def __init__(self, timeout: float = 60.0, stream_in=None, stream_out=None) -> None:
        self.timeout = timeout
        self.inp = stream_in or sys.stdin
        self.out = stream_out or sys.stderr

    def ask(self, req: ConfirmRequest) -> bool:
        a, d = req.action, req.decision
        crop = ""
        if req.crop_png:
            fd, path = tempfile.mkstemp(prefix="parachute-crop-", suffix=".png")
            with os.fdopen(fd, "wb") as f:
                f.write(req.crop_png)
            crop = f"\n  screen crop around target: {path}"
        print(
            f"\n[parachute] CONFIRM {a.brief()}\n"
            f"  window : {req.window}\n"
            f"  origin : {d.origin}\n"
            f"  why    : {'; '.join(d.reasons) or 'policy'}{crop}\n"
            f"  allow? [y/N] (auto-deny in {self.timeout:.0f}s) ",
            end="", file=self.out, flush=True,
        )
        try:
            ready, _, _ = select.select([self.inp], [], [], self.timeout)
        except (ValueError, OSError):
            return False
        if not ready:
            print("timeout -> denied", file=self.out)
            return False
        return self.inp.readline().strip().lower() in ("y", "yes")
