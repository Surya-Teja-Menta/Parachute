"""An in-memory backend for unit tests and dry runs. Records every call."""

from __future__ import annotations

from PIL import Image

from .base import StopFn, WindowInfo


class MockBackend:
    def __init__(self, size: tuple[int, int] = (800, 600), windows: list[WindowInfo] | None = None) -> None:
        self.size = size
        self._windows = windows or [WindowInfo(1, "Main", "fixture Fixture", 0, 0, size[0], size[1])]
        self.active = self._windows[0]
        self.calls: list[tuple] = []
        self._ptr = (0, 0)
        self.fail_on: str | None = None
        self.at: WindowInfo | None = None  # tests can force what window_at returns

    def screen_size(self):
        return self.size

    def screenshot(self):
        return Image.new("RGB", self.size, (200, 200, 200))

    def active_window(self):
        return self.active

    def windows(self):
        return list(self._windows)

    def window_at(self, x, y):
        if self.at is not None:
            return self.at
        for w in reversed(self._windows):
            if w.x <= x < w.x + w.w and w.y <= y < w.y + w.h:
                return w
        return None

    def pointer(self):
        return self._ptr

    def _rec(self, *c):
        self.calls.append(c)

    def move(self, x, y):
        self._ptr = (x, y)
        self._rec("move", x, y)

    def click(self, x, y, button=1, count=1):
        self._ptr = (x, y)
        self._rec("click", x, y, button, count)

    def drag(self, x1, y1, x2, y2):
        self._ptr = (x2, y2)
        self._rec("drag", x1, y1, x2, y2)

    def scroll(self, x, y, amount):
        self._rec("scroll", x, y, amount)

    def type_text(self, text: str, should_stop: StopFn, chunk: int = 2) -> int:
        typed = ""
        for i in range(0, len(text), chunk):
            if should_stop():
                break
            typed += text[i : i + chunk]
        self._rec("type", typed)
        return len(typed)

    def key(self, combo):
        self._rec("key", combo)

    def release_all(self):
        self._rec("release_all")
