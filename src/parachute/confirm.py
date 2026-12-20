"""Asking the human.

The prompt shows ground truth the model cannot forge: the real active window,
the policy's reasons, and a crop of the screen around where the pointer will
land. Reading the model's own description of a click is not a safe way to
approve it.
"""

from __future__ import annotations

import html
import os
import select
import sys
import tempfile
import unicodedata
from dataclasses import dataclass
from typing import Protocol

from .actions import Action
from .policy import Decision
from .redact import redact


def clean(s: str, limit: int = 200) -> str:
    """Make untrusted text (window titles, model-supplied labels) safe to show in a prompt:
    no control characters (so no terminal escape codes and no forged extra lines), no invisible
    format characters, bounded length."""
    out = []
    s = str(s)
    for ch in s:
        if ch in "\n\r":
            out.append(" ⏎ ")
        elif unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp"):
            out.append("?")
        else:
            out.append(ch)
    t = "".join(out)
    return t if len(t) <= limit else t[: limit - 1] + "…"


def describe(a: Action) -> str:
    """What the human is asked to approve. Typing includes a redacted preview of the text, so that
    approving it is an informed decision rather than "type[12 chars]"."""
    if a.kind == "type":
        return f'type[{len(a.text)} chars]: "{clean(redact(a.text), 120)}"'
    return clean(a.brief(), 300)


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
            f"\n[parachute] CONFIRM {describe(a)}\n"
            f"  window : {clean(req.window)}\n"
            f"  origin : {clean(d.origin, 20)}\n"
            f"  why    : {clean('; '.join(d.reasons) or 'policy', 600)}{crop}\n"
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


class CommandConfirmer:
    """A real dialog (zenity or kdialog) for when Parachute runs from a hotkey with no terminal.

    The prompt text is passed as a single argv element and no shell is involved,
    so nothing in a window title or action can inject a command. A closed,
    timed-out or failed dialog is a denial.
    """

    def __init__(self, timeout: float = 60.0, runner=None, which=None) -> None:
        import shutil
        import subprocess

        self.timeout = timeout
        self._run = runner or subprocess.run
        self._which = which or shutil.which

    def _argv(self, text: str) -> list[str] | None:
        if self._which("zenity"):
            return ["zenity", "--question", "--title=Parachute: confirm action", "--no-markup", f"--text={text}",
                    f"--timeout={int(self.timeout)}", "--ok-label=Allow", "--cancel-label=Deny"]
        if self._which("kdialog"):
            return ["kdialog", "--title", "Parachute: confirm action", "--yesno", html.escape(text)]
        return None

    def ask(self, req: ConfirmRequest) -> bool:
        a, d = req.action, req.decision
        text = (f"Allow this action?\n\n{describe(a)}\n\nWindow: {clean(req.window)}\n"
                f"Origin: {clean(d.origin, 20)}\nWhy: {clean('; '.join(d.reasons) or 'policy', 600)}")
        argv = self._argv(text[:1500])
        if argv is None:
            return False
        try:
            r = self._run(argv, timeout=self.timeout + 5, capture_output=True, check=False)
        except Exception:
            return False
        return r.returncode == 0
