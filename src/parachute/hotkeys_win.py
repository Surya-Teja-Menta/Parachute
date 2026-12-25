"""Global hotkeys on Windows (RegisterHotKey), same interface as the X11 listener."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable
from ctypes import wintypes

from .hotkeys import HotkeyError

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT = 0x0312, 0x0012
_MODS = {"alt": MOD_ALT, "ctrl": MOD_CONTROL, "control": MOD_CONTROL, "shift": MOD_SHIFT,
         "super": MOD_WIN, "win": MOD_WIN, "meta": MOD_WIN}
_NAMED = {"esc": 0x1B, "escape": 0x1B, "space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09,
          "backspace": 0x08, "delete": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
          "pageup": 0x21, "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28}


def parse_hotkey_win(spec: str) -> tuple[int, int]:
    """``"ctrl+alt+space"`` -> (modifier mask, virtual key). Pure, so tested everywhere."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if len(parts) < 2:
        raise HotkeyError(f"hotkey {spec!r} needs at least one modifier, e.g. ctrl+alt+space")
    mask = 0
    for m in parts[:-1]:
        if m not in _MODS:
            raise HotkeyError(f"unknown modifier {m!r} in {spec!r} (use ctrl, alt, shift, super)")
        mask |= _MODS[m]
    key = parts[-1]
    if key in _NAMED:
        return mask, _NAMED[key]
    if len(key) == 1 and key.isascii() and key.isalnum():
        return mask, ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= 24:
        return mask, 0x70 + int(key[1:]) - 1
    raise HotkeyError(f"no key named {key!r} in {spec!r}")


class WindowsHotkeyListener:  # pragma: no cover - exercised on Windows in CI
    def __init__(self, bindings: dict[str, Callable[[], None]], display: str | None = None) -> None:
        if sys.platform != "win32":
            raise HotkeyError("the Windows hotkey listener only runs on Windows")
        self.bindings = bindings
        self._ready = threading.Event()
        self._err: str | None = None
        self._tid = 0
        self._t: threading.Thread | None = None

    def start(self) -> None:
        self._t = threading.Thread(target=self._loop, name="parachute-hotkeys", daemon=True)
        self._t.start()
        self._ready.wait(5)
        if self._err:
            raise HotkeyError(self._err)

    def close(self) -> None:
        if self._tid:
            ctypes.windll.user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        if self._t:
            self._t.join(2)

    def _loop(self) -> None:
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        self._tid = kernel32.GetCurrentThreadId()
        table: dict[int, Callable[[], None]] = {}
        try:
            for i, (spec, fn) in enumerate(self.bindings.items(), start=1):
                mask, vk = parse_hotkey_win(spec)
                if not user32.RegisterHotKey(None, i, mask | MOD_NOREPEAT, vk):
                    raise HotkeyError(f"another program already owns hotkey {spec!r}; choose a different one")
                table[i] = fn
        except HotkeyError as e:
            self._err = str(e)
        self._ready.set()
        if self._err:
            for i in table:
                user32.UnregisterHotKey(None, i)
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam in table:
                    try:
                        table[msg.wParam]()
                    except Exception:  # a broken callback must not kill the listener
                        pass
        finally:
            for i in table:
                user32.UnregisterHotKey(None, i)


def make_listener(bindings: dict[str, Callable[[], None]], display: str | None = None):
    """The global-hotkey listener for this OS."""
    if sys.platform == "win32":
        return WindowsHotkeyListener(bindings, display)
    if sys.platform == "darwin":
        raise HotkeyError("global hotkeys are not available on macOS yet; bind `parachute stop` to a shortcut "
                          "in System Settings -> Keyboard instead")
    from .hotkeys import HotkeyListener

    return HotkeyListener(bindings, display)
