"""Wait for the screen to stop changing, instead of sleeping a fixed time.

A fixed sleep is either too short (the model sees a half-drawn screen) or too
long (every step pays for it). This polls a tiny thumbnail and returns as soon
as two consecutive captures match, or at ``max_s``. The final full-size capture
is handed back so the next step does not need to take another one.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable

from PIL import Image

from .backends.base import Backend


def _sig(img: Image.Image) -> bytes:
    return hashlib.blake2b(img.convert("L").resize((64, 48), Image.BILINEAR).tobytes(), digest_size=8).digest()


def wait_stable(
    backend: Backend,
    max_s: float = 1.0,
    interval: float = 0.05,
    stop: Callable[[], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> tuple[Image.Image, float, bool]:
    """Return (last_image, seconds_waited, settled)."""
    t0 = clock()
    prev = None
    while True:
        img = backend.screenshot()
        s = _sig(img)
        if prev is not None and s == prev:
            return img, clock() - t0, True
        prev = s
        if clock() - t0 >= max_s or (stop and stop()):
            return img, clock() - t0, False
        sleep(interval)
