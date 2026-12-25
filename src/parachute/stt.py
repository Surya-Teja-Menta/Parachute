"""Voice input.

A transcriber is anything that turns speech into one line of text; the text then goes
through the very same policy as typed input, so a spoken command can never skip a
confirmation. Speech is push-to-talk: the microphone is only read while a command is
being listened for, never in the background.

Two kinds are built in:

* ``local``: records from the default microphone, waits for you to finish speaking
  (it notices the pause, so no second keypress), and transcribes on this computer with
  faster-whisper. No audio leaves the machine. Install with ``pip install
  'parachute-agent[voice]'``.
* a command: any program that prints the transcript on its first line of stdout.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol


class Transcriber(Protocol):
    def listen(self) -> str: ...


# --------------------------------------------------------------------------- endpointing
@dataclass
class Endpointer:
    """Decides when an utterance starts and ends from a stream of frame loudness values.

    Pure logic with no audio library, so it is tested on every platform. Loudness is
    compared with a noise floor measured from the first frames, so a fan or a noisy
    room does not count as speech.
    """

    frame_s: float = 0.03
    calibrate_s: float = 0.3
    start_ratio: float = 3.0  # speech = this many times louder than the noise floor
    min_level: float = 0.012  # ...and at least this loud (RMS, 0..1), so a silent room is not "speech"
    min_speech_s: float = 0.15
    end_silence_s: float = 0.8
    max_s: float = 20.0
    wait_s: float = 8.0  # give up if nobody speaks for this long

    def __post_init__(self) -> None:
        self._floor_samples: list[float] = []
        self._floor = 0.0
        self._t = 0.0
        self._speech_run = 0.0
        self._silence_run = 0.0
        self.started = False
        self.done = False
        self.reason = ""

    @property
    def threshold(self) -> float:
        return max(self._floor * self.start_ratio, self.min_level)

    def feed(self, level: float) -> bool:
        """Give one frame's loudness. Returns True once the utterance is complete (or abandoned)."""
        if self.done:
            return True
        self._t += self.frame_s
        if self._t <= self.calibrate_s:
            self._floor_samples.append(level)
            self._floor = sum(self._floor_samples) / len(self._floor_samples)
            return False
        loud = level >= self.threshold
        if not self.started:
            self._speech_run = self._speech_run + self.frame_s if loud else 0.0
            if self._speech_run >= self.min_speech_s:
                self.started = True
                self._silence_run = 0.0
            elif self._t >= self.wait_s:
                self.done, self.reason = True, "no speech"
            return self.done
        self._silence_run = 0.0 if loud else self._silence_run + self.frame_s
        if self._silence_run >= self.end_silence_s:
            self.done, self.reason = True, "end of speech"
        elif self._t >= self.max_s:
            self.done, self.reason = True, "too long"
        return self.done


# --------------------------------------------------------------------------- transcribers
class LocalWhisperTranscriber:
    """Microphone -> faster-whisper, entirely on this computer."""

    def __init__(self, model: str = "base.en", language: str | None = None, device: str = "auto",
                 on_status: Callable[[str], None] | None = None, endpointer: Callable[[], Endpointer] = Endpointer) -> None:
        self.model_name, self.language, self.device = model, language, device
        self.say = on_status or (lambda s: print(f"[parachute] {s}", file=sys.stderr, flush=True))
        self._new_endpointer = endpointer
        self._model = None

    def _load(self):
        try:
            import numpy  # noqa: F401
            import sounddevice  # noqa: F401
            from faster_whisper import WhisperModel
        except ImportError as e:
            raise RuntimeError("voice needs extra packages: pip install 'parachute-agent[voice]'") from e
        if self._model is None:
            self.say(f"loading speech model {self.model_name} (first run downloads it)")
            self._model = WhisperModel(self.model_name, device=self.device, compute_type="auto")
        return self._model

    def _record(self):
        import numpy as np
        import sounddevice as sd

        rate = 16000
        ep = self._new_endpointer()
        block = int(rate * ep.frame_s)
        chunks, pre = [], []
        with sd.InputStream(samplerate=rate, channels=1, dtype="float32", blocksize=block) as stream:
            self.say("listening")
            while True:
                data, _ = stream.read(block)
                frame = data[:, 0].copy()
                level = float(np.sqrt(np.mean(frame * frame))) if frame.size else 0.0
                done = ep.feed(level)
                if ep.started:
                    if pre:  # keep the half-second before speech was noticed, so the first word is not clipped
                        chunks.extend(pre)
                        pre.clear()
                    chunks.append(frame)
                else:
                    pre.append(frame)
                    del pre[:-int(0.5 / ep.frame_s)]
                if done:
                    break
        if not ep.started or not chunks:
            return None
        return np.concatenate(chunks)

    def listen(self) -> str:
        model = self._load()
        audio = self._record()
        if audio is None:
            return ""
        segments, _ = model.transcribe(audio, language=self.language, beam_size=1, vad_filter=True,
                                       condition_on_previous_text=False)
        return " ".join(s.text.strip() for s in segments).strip()


class CommandTranscriber:
    """Runs a user-supplied command and takes the first line of stdout."""

    def __init__(self, command: str, timeout: float = 60.0) -> None:
        self.argv = shlex.split(command, posix=sys.platform != "win32")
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


def make_transcriber(spec: str, on_status: Callable[[str], None] | None = None) -> Transcriber:
    """``local``, ``local:small.en`` (a faster-whisper model), or a shell-style command."""
    s = spec.strip()
    if s == "local" or s.startswith("local:"):
        return LocalWhisperTranscriber(model=(s.split(":", 1)[1] or "base.en") if ":" in s else "base.en",
                                       on_status=on_status)
    return CommandTranscriber(s)


__all__ = ["CommandTranscriber", "Endpointer", "LocalWhisperTranscriber", "Transcriber", "make_transcriber"]
