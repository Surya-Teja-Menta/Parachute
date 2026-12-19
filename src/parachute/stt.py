"""Voice input, kept deliberately thin.

Parachute does not bundle a speech model. A transcriber is anything that turns
speech into one line of text, and the text then goes through the very same
policy as typed input. Two properties follow by design:

* Speech is **push-to-talk**: the microphone is only read while your command
  runs. (Skydive's help says listening counts toward usage even when you are not
  speaking.)
* A spoken command cannot bypass confirmation: voice and text are one path.
"""

from __future__ import annotations

import shlex
import subprocess
from typing import Protocol


class Transcriber(Protocol):
    def listen(self) -> str: ...


class CommandTranscriber:
    """Runs a user-supplied command and takes the first line of stdout.

    Example: ``--stt-cmd "my-whisper-ptt.sh"`` where the script records until a
    key is released and prints the transcript.
    """

    def __init__(self, command: str, timeout: float = 60.0) -> None:
        self.argv = shlex.split(command)
        if not self.argv:
            raise ValueError("empty speech command")
        self.timeout = timeout

    def listen(self) -> str:
        try:
            out = subprocess.run(
                self.argv, capture_output=True, text=True, timeout=self.timeout, check=True, stdin=subprocess.DEVNULL
            ).stdout
        except (subprocess.SubprocessError, OSError) as e:
            raise RuntimeError(f"speech command failed: {type(e).__name__}") from None
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        return lines[0] if lines else ""
