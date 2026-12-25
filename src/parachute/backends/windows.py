"""Windows backend: user32 through ctypes, no extra dependencies beyond Pillow.

Screenshots come from Pillow's ImageGrab, input goes through SendInput, windows are
listed with EnumWindows. Typing uses Unicode key events, so any character can be typed,
not just Latin-1.

Limits worth knowing: Windows does not let a normal process send input to an
elevated (administrator) window, and only the primary monitor is captured.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes

from PIL import Image

from .base import BackendError, StopFn, WindowInfo

IS_WINDOWS = sys.platform == "win32"

# -- constants ---------------------------------------------------------------------
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 0x1, 0x2, 0x4
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x2, 0x4
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x8, 0x10
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x20, 0x40
MOUSEEVENTF_WHEEL = 0x800
WHEEL_DELTA = 120
SM_CXSCREEN, SM_CYSCREEN = 0, 1

_MODS = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "super": 0x5B, "win": 0x5B, "meta": 0x5B}
_NAMED = {
    "enter": 0x0D, "return": 0x0D, "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
}
_EXTENDED = {0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x5B}


def parse_combo(combo: str) -> tuple[list[int], int, bool]:
    """``"ctrl+shift+t"`` -> (modifier virtual keys, main virtual key, needs_shift).

    Pure function, so it is tested on every platform. A single character that needs Shift
    on a US layout ("A", "?") is reported through ``needs_shift`` by the caller after it
    asks the keyboard layout; here only named keys and letters/digits are resolved.
    """
    parts = [p for p in combo.replace("-", "+").split("+") if p]
    if not parts:
        raise BackendError("empty key combination")
    *mods, main = parts
    mod_vks = []
    for m in mods:
        vk = _MODS.get(m.lower())
        if vk is None:
            raise BackendError(f"unknown modifier {m!r}")
        mod_vks.append(vk)
    low = main.lower()
    if low in _NAMED:
        return mod_vks, _NAMED[low], False
    if low.startswith("f") and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
        return mod_vks, 0x70 + int(low[1:]) - 1, False
    if len(main) == 1:
        c = main
        if c.isascii() and c.isalnum():
            return mod_vks, ord(c.upper()), c.isupper()
        return mod_vks, -ord(c), False  # negative: resolve through the keyboard layout
    raise BackendError(f"unknown key {main!r}")


if IS_WINDOWS:  # pragma: no cover - exercised only on Windows
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ULONG_PTR = wintypes.WPARAM

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.VkKeyScanW.argtypes = [wintypes.WCHAR]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                    ctypes.POINTER(wintypes.DWORD)]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [_WNDENUMPROC, wintypes.LPARAM]
    try:
        dwm = ctypes.WinDLL("dwmapi")
    except OSError:
        dwm = None


class WindowsBackend:
    def __init__(self, display_name: str | None = None) -> None:
        if not IS_WINDOWS:
            raise BackendError("the Windows backend only runs on Windows")
        if ctypes.sizeof(INPUT) != (40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28):
            raise BackendError("unexpected INPUT structure size; cannot send input safely")
        try:  # real pixels, not scaled ones: the model's coordinates must match the cursor's
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                user32.SetProcessDPIAware()
            except Exception:
                pass
        self._held_keys: set[int] = set()
        self._held_buttons: set[int] = set()
        self._last_pointer: tuple[int, int] | None = None

    # -- observation -------------------------------------------------------------
    def screen_size(self) -> tuple[int, int]:
        return user32.GetSystemMetrics(SM_CXSCREEN), user32.GetSystemMetrics(SM_CYSCREEN)

    def screenshot(self) -> Image.Image:
        from PIL import ImageGrab

        try:
            return ImageGrab.grab().convert("RGB")
        except OSError as e:
            raise BackendError(f"screen capture failed: {e}") from e

    def pointer(self) -> tuple[int, int]:
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    @staticmethod
    def _exe_stem(hwnd) -> str:
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return os.path.splitext(os.path.basename(buf.value))[0].lower()
        finally:
            kernel32.CloseHandle(h)
        return ""

    def _info(self, hwnd) -> WindowInfo | None:
        if not hwnd:
            return None
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        cls = self._exe_stem(hwnd)
        if not cls:
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, 256)
            cls = cbuf.value.lower()
        return WindowInfo(int(hwnd), buf.value, cls, rect.left, rect.top,
                          rect.right - rect.left, rect.bottom - rect.top)

    def _cloaked(self, hwnd) -> bool:
        if dwm is None:
            return False
        v = wintypes.DWORD()
        try:
            dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(v), ctypes.sizeof(v))  # DWMWA_CLOAKED
        except Exception:
            return False
        return bool(v.value)

    def active_window(self) -> WindowInfo | None:
        return self._info(user32.GetForegroundWindow())

    def windows(self) -> list[WindowInfo]:
        """Visible top-level windows, topmost first (EnumWindows walks the z-order top down)."""
        out: list[WindowInfo] = []

        def cb(hwnd, _):
            if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and not self._cloaked(hwnd):
                if user32.GetWindowTextLengthW(hwnd) > 0:
                    info = self._info(hwnd)
                    if info and info.w > 0 and info.h > 0:
                        out.append(info)
            return True

        user32.EnumWindows(_WNDENUMPROC(cb), 0)
        return out

    def window_at(self, x: int, y: int) -> WindowInfo | None:
        for w in self.windows():
            if w.x <= x < w.x + w.w and w.y <= y < w.y + w.h:
                return w
        return None

    # -- input -------------------------------------------------------------------
    @staticmethod
    def _send(*events: INPUT) -> None:
        arr = (INPUT * len(events))(*events)
        if user32.SendInput(len(events), arr, ctypes.sizeof(INPUT)) != len(events):
            err = ctypes.get_last_error()
            raise BackendError(f"Windows refused the input (error {err}); the target window may be elevated")

    @staticmethod
    def _mouse(flags: int, data: int = 0) -> INPUT:
        i = INPUT(type=INPUT_MOUSE)
        i.mi = MOUSEINPUT(0, 0, data & 0xFFFFFFFF, flags, 0, 0)
        return i

    @staticmethod
    def _kbd(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
        i = INPUT(type=INPUT_KEYBOARD)
        i.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
        return i

    def move(self, x: int, y: int) -> None:
        if not user32.SetCursorPos(int(x), int(y)):
            raise BackendError("could not move the pointer")
        self._last_pointer = self.pointer()

    _BTN = {1: (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP), 2: (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
            3: (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP)}

    def _button(self, button: int, down: bool) -> None:
        d, u = self._BTN.get(button, self._BTN[1])
        self._send(self._mouse(d if down else u))
        (self._held_buttons.add if down else self._held_buttons.discard)(button)

    def click(self, x: int, y: int, button: int = 1, count: int = 1) -> None:
        self.move(x, y)
        for _ in range(count):
            self._button(button, True)
            self._button(button, False)
            time.sleep(0.02)

    def drag(self, x1: int, y1: int, x2: int, y2: int) -> None:
        self.move(x1, y1)
        self._button(1, True)
        try:
            for i in range(1, 9):
                self.move(x1 + (x2 - x1) * i // 8, y1 + (y2 - y1) * i // 8)
                time.sleep(0.01)
        finally:
            self._button(1, False)

    def scroll(self, x: int, y: int, amount: int) -> None:
        self.move(x, y)
        notches = min(abs(amount), 50)
        delta = -WHEEL_DELTA if amount > 0 else WHEEL_DELTA  # positive amount = down = negative wheel
        for _ in range(notches):
            self._send(self._mouse(MOUSEEVENTF_WHEEL, delta))

    def _key(self, vk: int, down: bool) -> None:
        flags = (0 if down else KEYEVENTF_KEYUP) | (KEYEVENTF_EXTENDEDKEY if vk in _EXTENDED else 0)
        self._send(self._kbd(vk=vk, flags=flags))
        (self._held_keys.add if down else self._held_keys.discard)(vk)

    def _unicode(self, code_unit: int, down: bool) -> None:
        self._send(self._kbd(scan=code_unit, flags=KEYEVENTF_UNICODE | (0 if down else KEYEVENTF_KEYUP)))

    def type_text(self, text: str, should_stop: StopFn, chunk: int = 2) -> int:
        typed = 0
        for i in range(0, len(text), chunk):
            if should_stop():
                break
            for ch in text[i : i + chunk]:
                if ch in "\r\n":
                    self._key(0x0D, True)
                    self._key(0x0D, False)
                elif ch == "\t":
                    self._key(0x09, True)
                    self._key(0x09, False)
                else:
                    data = ch.encode("utf-16-le")
                    for j in range(0, len(data), 2):
                        unit = int.from_bytes(data[j : j + 2], "little")
                        self._unicode(unit, True)
                        self._unicode(unit, False)
                typed += 1
            time.sleep(0.001)
        return typed

    def key(self, combo: str) -> None:
        mods, vk, shift = parse_combo(combo)
        if vk < 0:  # a punctuation character: ask the keyboard layout which key makes it
            r = user32.VkKeyScanW(chr(-vk))
            if r == -1:
                raise BackendError(f"no key on this keyboard layout types {chr(-vk)!r}")
            vk, shift = r & 0xFF, bool(r & 0x100)
        try:
            for m in mods:
                self._key(m, True)
            if shift:
                self._key(0x10, True)
            self._key(vk, True)
            self._key(vk, False)
        finally:
            self.release_all()

    def release_all(self) -> None:
        for vk in list(self._held_keys):
            try:
                self._key(vk, False)
            except BackendError:
                self._held_keys.discard(vk)
        for b in list(self._held_buttons):
            try:
                self._button(b, False)
            except BackendError:
                self._held_buttons.discard(b)

    # -- human takeover ----------------------------------------------------------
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
