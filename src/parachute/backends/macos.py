"""macOS backend: Quartz (pyobjc) for windows and input, Pillow for screenshots.

EXPERIMENTAL. Written against Apple's documented APIs but not yet run on real
hardware by the author; CI only checks that it imports and parses key names. Needs
Accessibility and Screen Recording permission for the terminal or app that runs it
(System Settings -> Privacy & Security). Please report what breaks.
"""

from __future__ import annotations

import sys
import time

from PIL import Image

from .base import BackendError, StopFn, WindowInfo

IS_MAC = sys.platform == "darwin"

try:  # pragma: no cover - only on macOS with pyobjc installed
    import Quartz
except ImportError:
    Quartz = None  # type: ignore[assignment]

# US-layout virtual key codes (kVK_ANSI_*), enough for shortcuts.
_LETTERS = dict(zip("asdfhgzxcvbqweryt", [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17], strict=True))
_LETTERS.update(zip("ouipljknm", [31, 32, 34, 35, 37, 38, 40, 45, 46], strict=True))
_DIGITS = dict(zip("1234567890", [18, 19, 20, 21, 23, 22, 26, 28, 25, 29], strict=True))
_NAMED = {
    "enter": 36, "return": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 117, "del": 117,
    "esc": 53, "escape": 53, "left": 123, "right": 124, "down": 125, "up": 126,
    "home": 115, "end": 119, "pageup": 116, "pgup": 116, "pagedown": 121, "pgdn": 121,
}
_FLAGS = {"ctrl": 0x40000, "control": 0x40000, "shift": 0x20000, "alt": 0x80000, "option": 0x80000,
          "super": 0x100000, "cmd": 0x100000, "command": 0x100000, "meta": 0x100000, "win": 0x100000}


def parse_combo(combo: str) -> tuple[int, int]:
    """``"cmd+shift+t"`` -> (modifier flag mask, virtual key code). Pure, so tested everywhere."""
    parts = [p for p in combo.replace("-", "+").split("+") if p]
    if not parts:
        raise BackendError("empty key combination")
    *mods, main = parts
    mask = 0
    for m in mods:
        f = _FLAGS.get(m.lower())
        if f is None:
            raise BackendError(f"unknown modifier {m!r}")
        mask |= f
    low = main.lower()
    if low in _NAMED:
        return mask, _NAMED[low]
    if len(low) == 1 and low in _LETTERS:
        return mask, _LETTERS[low]
    if len(low) == 1 and low in _DIGITS:
        return mask, _DIGITS[low]
    raise BackendError(f"unknown key {main!r}")


class MacBackend:  # pragma: no cover - needs a Mac
    def __init__(self, display_name: str | None = None) -> None:
        if not IS_MAC:
            raise BackendError("the macOS backend only runs on macOS")
        if Quartz is None:
            raise BackendError("pyobjc is not installed: pip install 'parachute-agent[macos]'")
        self._last_pointer: tuple[int, int] | None = None
        self._held: set[int] = set()

    def screen_size(self) -> tuple[int, int]:
        b = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())
        return int(b.size.width), int(b.size.height)

    def screenshot(self) -> Image.Image:
        from PIL import ImageGrab

        img = ImageGrab.grab().convert("RGB")
        w, h = self.screen_size()
        return img.resize((w, h)) if img.size != (w, h) else img  # Retina: back to points

    def pointer(self) -> tuple[int, int]:
        p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return int(p.x), int(p.y)

    def _windows(self) -> list[WindowInfo]:
        opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        out = []
        for w in Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer", 1) != 0:
                continue
            b = w["kCGWindowBounds"]
            out.append(WindowInfo(int(w["kCGWindowNumber"]), str(w.get("kCGWindowName", "") or ""),
                                  str(w.get("kCGWindowOwnerName", "") or "").lower(),
                                  int(b["X"]), int(b["Y"]), int(b["Width"]), int(b["Height"])))
        return out  # front to back

    def windows(self) -> list[WindowInfo]:
        return self._windows()

    def active_window(self) -> WindowInfo | None:
        ws = self._windows()
        return ws[0] if ws else None

    def window_at(self, x: int, y: int) -> WindowInfo | None:
        for w in self._windows():
            if w.x <= x < w.x + w.w and w.y <= y < w.y + w.h:
                return w
        return None

    def _post(self, ev) -> None:
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)

    def move(self, x: int, y: int) -> None:
        self._post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), 0))
        self._last_pointer = (x, y)

    def _btn(self, x: int, y: int, button: int, down: bool, clicks: int = 1) -> None:
        kinds = {1: (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft),
                 3: (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight),
                 2: (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp, Quartz.kCGMouseButtonCenter)}
        d, u, b = kinds.get(button, kinds[1])
        ev = Quartz.CGEventCreateMouseEvent(None, d if down else u, (x, y), b)
        Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, clicks)
        self._post(ev)

    def click(self, x: int, y: int, button: int = 1, count: int = 1) -> None:
        self.move(x, y)
        for n in range(1, count + 1):
            self._btn(x, y, button, True, n)
            self._btn(x, y, button, False, n)
            time.sleep(0.02)

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        self.move(x1, y1)
        self._btn(x1, y1, 1, True)
        try:
            for i in range(1, 9):
                x, y = x1 + (x2 - x1) * i // 8, y1 + (y2 - y1) * i // 8
                self._post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDragged, (x, y), 0))
                self._last_pointer = (x, y)
                time.sleep(0.01)
        finally:
            self._btn(x2, y2, 1, False)

    def scroll(self, x: int, y: int, amount: int) -> None:
        self.move(x, y)
        ev = Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, -max(-50, min(50, amount)))
        self._post(ev)

    def type_text(self, text: str, should_stop: StopFn, chunk: int = 2) -> int:
        typed = 0
        for i in range(0, len(text), chunk):
            if should_stop():
                break
            for ch in text[i : i + chunk]:
                for down in (True, False):
                    ev = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                    Quartz.CGEventKeyboardSetUnicodeString(ev, len(ch), ch)
                    self._post(ev)
                typed += 1
            time.sleep(0.001)
        return typed

    def key(self, combo: str) -> None:
        mask, code = parse_combo(combo)
        for down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(None, code, down)
            Quartz.CGEventSetFlags(ev, mask)
            self._post(ev)

    def release_all(self) -> None:
        for b in (1, 2, 3):
            try:
                x, y = self.pointer()
                self._btn(x, y, b, False)
            except Exception:
                pass

    def takeover_probe(self, tolerance: int = 4) -> str | None:
        if self._last_pointer is None:
            return None
        cx, cy = self.pointer()
        lx, ly = self._last_pointer
        if abs(cx - lx) > tolerance or abs(cy - ly) > tolerance:
            return "human took over the pointer"
        return None

    def close(self) -> None:
        self.release_all()
