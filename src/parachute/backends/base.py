"""The interface a platform backend implements.

Keeping this small is the point: porting Parachute to another OS means writing
one class, and the safety logic never touches platform code.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from PIL import Image


class BackendError(RuntimeError):
    """The platform refused or could not perform an operation."""


@dataclass(frozen=True)
class WindowInfo:
    wid: int
    title: str
    wm_class: str
    x: int
    y: int
    w: int
    h: int

    def label(self) -> str:
        return f"{self.wm_class} | {self.title}"


StopFn = Callable[[], bool]


@runtime_checkable
class Backend(Protocol):
    def screen_size(self) -> tuple[int, int]: ...
    def screenshot(self) -> Image.Image: ...
    def active_window(self) -> WindowInfo | None: ...
    def windows(self) -> list[WindowInfo]: ...
    def window_at(self, x: int, y: int) -> WindowInfo | None:
        """Topmost visible top-level window containing the point: where a click really lands."""
        ...

    def pointer(self) -> tuple[int, int]: ...
    def move(self, x: int, y: int) -> None: ...
    def click(self, x: int, y: int, button: int = 1, count: int = 1) -> None: ...
    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None: ...
    def scroll(self, x: int, y: int, amount: int) -> None: ...
    def type_text(self, text: str, should_stop: StopFn, chunk: int = 2) -> int:
        """Type ``text``; check ``should_stop`` every ``chunk`` characters.

        Returns how many characters were actually typed. After ``should_stop``
        returns True, at most ``chunk`` further characters may be typed.
        """
        ...

    def key(self, combo: str) -> None: ...
    def release_all(self) -> None: ...
