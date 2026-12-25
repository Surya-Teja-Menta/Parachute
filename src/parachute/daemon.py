"""Always-on mode: press a hotkey, say what you want, Parachute does it.

    ctrl+alt+space   ask for a task (acts only in the window you were in)
    ctrl+alt+Escape  stop immediately

The daemon survives failed runs, provider outages and dialog problems: an
error ends that run, is reported, and the daemon keeps listening.
"""

from __future__ import annotations

import os
import queue
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable
from typing import Any

from .hotkeys_win import make_listener


def default_ask(ask_cmd: str | None = None) -> Callable[[], str | None]:
    """Return a function that asks the person for a task. None = cancelled."""

    def ask() -> str | None:
        argv = None
        if ask_cmd:
            import shlex

            argv = shlex.split(ask_cmd)
        elif sys.platform == "win32":
            argv = ["powershell", "-NoProfile", "-Command",
                    "Add-Type -AssemblyName Microsoft.VisualBasic; "
                    "[Microsoft.VisualBasic.Interaction]::InputBox('What should I do in this window?','Parachute')"]
        elif sys.platform == "darwin":
            argv = ["osascript", "-e",
                    'text returned of (display dialog "What should I do in this window?" default answer "" with title "Parachute")']
        elif shutil.which("zenity"):
            argv = ["zenity", "--entry", "--title=Parachute", "--text=What should I do in this window?"]
        elif shutil.which("kdialog"):
            argv = ["kdialog", "--inputbox", "What should I do in this window?"]
        if argv is None:
            if sys.stdin.isatty():
                try:
                    return input("parachute> ").strip() or None
                except EOFError:
                    return None
            return None
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=300, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        out = r.stdout.strip().splitlines()
        return out[0].strip() if r.returncode == 0 and out else None

    return ask


def voice_ask(transcriber, report: Callable[[str], None]) -> Callable[[], str | None]:
    """Ask by voice: the hotkey starts listening, silence ends it. Nothing is heard between hotkeys."""

    def ask() -> str | None:
        try:
            heard = transcriber.listen().strip()
        except Exception as e:  # missing model, no microphone: say so instead of dying
            report(f"could not listen: {type(e).__name__}: {str(e)[:150]}")
            return None
        if heard:
            report(f"heard: {heard}")
        return heard or None

    return ask


def notify(msg: str) -> None:
    print(f"[parachute] {msg}", file=sys.stderr, flush=True)
    if sys.platform == "darwin" and shutil.which("osascript"):
        try:
            subprocess.run(["osascript", "-e", 'display notification (system attribute "PARACHUTE_MSG") with title "Parachute"'],
                           env={**os.environ, "PARACHUTE_MSG": msg[:200]}, timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass
    if shutil.which("notify-send"):
        try:
            subprocess.run(["notify-send", "Parachute", msg[:200]], timeout=5, check=False)
        except (OSError, subprocess.TimeoutExpired):
            pass


class Daemon:
    def __init__(
        self,
        run_task: Callable[[str, str | None], Any],
        active_app: Callable[[], str | None],
        request_stop: Callable[[], None],
        ask: Callable[[], str | None],
        ask_hotkey: str = "ctrl+alt+space",
        stop_hotkey: str = "ctrl+alt+Escape",
        display: str | None = None,
        report: Callable[[str], None] = notify,
    ) -> None:
        self.run_task, self.active_app, self.request_stop, self.ask = run_task, active_app, request_stop, ask
        self.report = report
        self._q: queue.Queue[str] = queue.Queue()
        self._busy = threading.Event()
        self._quit = threading.Event()
        self.listener = make_listener({ask_hotkey: lambda: self._q.put("ask"), stop_hotkey: self._on_stop}, display)
        self.runs = 0

    def _on_stop(self) -> None:
        self.request_stop()
        self.report("stop requested")

    def start(self) -> None:
        self.listener.start()

    def close(self) -> None:
        self._quit.set()
        self.listener.close()

    def _work(self, task: str, app: str | None) -> None:
        msg = ""
        try:
            msg = str(self.run_task(task, app))
            self._backoff = 0.5
        except Exception as e:  # keep serving whatever happened
            msg = f"run failed: {type(e).__name__}: {str(e)[:150]}"
            self._quit.wait(self._backoff)
            self._backoff = min(self._backoff * 2, 10)
        finally:
            self.runs += 1
            self._busy.clear()  # before reporting: whoever reads the report may trigger again at once
        self.report(msg)

    def _drain(self) -> None:
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass

    def serve(self, max_runs: int | None = None) -> None:
        """Handle triggers until closed (or ``max_runs`` runs have finished).

        The agent runs on a worker thread, so a second trigger while it is busy is
        told so immediately instead of silently queueing a task for later.
        """
        self._backoff = 0.5
        worker: threading.Thread | None = None
        while not self._quit.is_set():
            if max_runs and self.runs >= max_runs and not self._busy.is_set():
                break
            try:
                self._q.get(timeout=0.2)
            except queue.Empty:
                continue
            if self._busy.is_set():
                self.report("already working; press the stop hotkey first")
                continue
            try:
                app = self.active_app()  # captured NOW: the dialog itself may take focus
                task = self.ask()
                self._drain()  # triggers pressed while the dialog was open are stale
                if not task:
                    continue
                self._busy.set()
                worker = threading.Thread(target=self._work, args=(task, app), name="parachute-run", daemon=True)
                worker.start()
            except Exception as e:
                self._busy.clear()
                self.report(f"could not start: {type(e).__name__}: {str(e)[:150]}")
        if worker:
            worker.join(10)
