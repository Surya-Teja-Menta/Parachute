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
import threading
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
        line = self._read_line()
        if line is None:
            print("timeout -> denied", file=self.out)
            return False
        return line.strip().lower() in ("y", "yes")

    def _read_line(self) -> str | None:
        """One line from the input, or None after the timeout. select() cannot watch a console on
        Windows, so there the read happens on a helper thread."""
        if sys.platform == "win32":
            box: list[str] = []
            t = threading.Thread(target=lambda: box.append(self.inp.readline()), daemon=True)
            t.start()
            t.join(self.timeout)
            return box[0] if box else None
        try:
            ready, _, _ = select.select([self.inp], [], [], self.timeout)
        except (ValueError, OSError):
            return ""
        return self.inp.readline() if ready else None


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
        if sys.platform == "win32" and self._which("powershell"):  # the prompt travels in an environment variable, never inside the script text
            return ["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName System.Windows.Forms; "
                    "$r = [System.Windows.Forms.MessageBox]::Show($env:PARACHUTE_PROMPT, 'Parachute: confirm action', "
                    "'YesNo', 'Warning', 'Button2', 'DefaultDesktopOnly'); if ($r -eq 'Yes') { exit 0 } else { exit 1 }"]
        if sys.platform == "darwin" and self._which("osascript"):
            return ["osascript", "-e",
                    'display dialog (system attribute "PARACHUTE_PROMPT") with title "Parachute: confirm action" '
                    'buttons {"Deny", "Allow"} default button "Deny" cancel button "Deny" with icon caution']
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
            r = self._run(argv, timeout=self.timeout + 5, capture_output=True, check=False,
                          env={**os.environ, "PARACHUTE_PROMPT": text[:1500]})
        except Exception:
            return False
        if argv[0] == "osascript":
            return r.returncode == 0 and "Allow" in (getattr(r, "stdout", b"") or b"").decode(errors="ignore")
        return r.returncode == 0
