"""Linux/X11 backend: python-xlib + the XTEST extension.

Tested end to end against Xvfb in CI. Wayland is not supported (compositors
deliberately block synthetic input; that needs a portal-based backend).
"""

from __future__ import annotations

import os
import time

from PIL import Image

from .base import BackendError, StopFn, WindowInfo

try:  # imported lazily so the rest of the package works without python-xlib
    from Xlib import XK, X
    from Xlib import display as xdisplay
    from Xlib import error as xerror
    from Xlib.ext import xtest
except ImportError:  # pragma: no cover
    X = None  # type: ignore[assignment]

_MOD_KEYSYMS = {
    "ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "super": "Super_L",
}
_KEY_ALIASES = {
    "enter": "Return", "return": "Return", "esc": "Escape", "escape": "Escape",
    "tab": "Tab", "space": "space", "backspace": "BackSpace", "delete": "Delete", "del": "Delete",
    "up": "Up", "down": "Down", "left": "Left", "right": "Right", "home": "Home", "end": "End",
    "pageup": "Prior", "pgup": "Prior", "pagedown": "Next", "pgdn": "Next", "insert": "Insert",
}


class X11Backend:
    def __init__(self, display_name: str | None = None) -> None:
        if X is None:
            raise BackendError("python-xlib is not installed: pip install 'parachute-agent[x11]'")
        if not display_name and not os.environ.get("DISPLAY"):
            raise BackendError("$DISPLAY is not set: Parachute needs an X11 session (Wayland is unsupported)")
        try:
            self._d = xdisplay.Display(display_name)
        except Exception as e:
            raise BackendError(f"cannot open X display {display_name or '$DISPLAY'}: {e}") from e
        if not self._d.has_extension("XTEST"):
            raise BackendError("X server lacks the XTEST extension")
        self._root = self._d.screen().root
        self._held: set[int] = set()
        self._last_pointer: tuple[int, int] | None = None

    # -- observation ---------------------------------------------------------
    def screen_size(self) -> tuple[int, int]:
        g = self._root.get_geometry()
        return g.width, g.height

    def screenshot(self) -> Image.Image:
        w, h = self.screen_size()
        raw = self._root.get_image(0, 0, w, h, X.ZPixmap, 0xFFFFFFFF)
        if raw.depth not in (24, 32):
            raise BackendError(f"unsupported X depth {raw.depth}; start the server with 24-bit colour")
        return Image.frombytes("RGB", (w, h), raw.data, "raw", "BGRX")

    def pointer(self) -> tuple[int, int]:
        p = self._root.query_pointer()
        return p.root_x, p.root_y

    def _info(self, win) -> WindowInfo | None:
        try:
            g = win.get_geometry()
            cls = win.get_wm_class()
            title = ""
            try:
                prop = win.get_full_property(self._d.intern_atom("_NET_WM_NAME"), 0)
                if prop is not None:
                    v = prop.value
                    title = v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else str(v)
            except Exception:
                pass
            if not title:
                title = win.get_wm_name() or ""
            return WindowInfo(
                wid=win.id, title=str(title), wm_class=" ".join(cls) if cls else "",
                x=g.x, y=g.y, w=g.width, h=g.height,
            )
        except (xerror.BadWindow, xerror.XError):
            return None

    def _toplevel(self, win):
        for _ in range(16):
            parent = win.query_tree().parent
            if parent is None or parent.id == self._root.id or parent == 0:
                return win
            win = parent
        return win

    def active_window(self) -> WindowInfo | None:
        try:
            prop = self._root.get_full_property(self._d.intern_atom("_NET_ACTIVE_WINDOW"), 0)
            if prop is not None and len(prop.value):
                wid = int(prop.value[0])
                if wid:
                    return self._info(self._d.create_resource_object("window", wid))
            focus = self._d.get_input_focus().focus
            if hasattr(focus, "query_tree") and focus.id != self._root.id:
                return self._info(self._toplevel(focus))
            child = self._root.query_pointer().child
            if child and child != X.NONE:
                return self._info(child)
        except (xerror.XError, AttributeError):
            return None
        return None

    def windows(self) -> list[WindowInfo]:
        out: list[WindowInfo] = []
        for w in self._root.query_tree().children:
            try:
                if w.get_attributes().map_state != X.IsViewable:
                    continue
            except xerror.XError:
                continue
            info = self._info(w)
            if info:
                out.append(info)
        return out

    def window_at(self, x: int, y: int) -> WindowInfo | None:
        # query_tree lists children bottom-to-top, so walk it in reverse
        for w in reversed(self._root.query_tree().children):
            try:
                if w.get_attributes().map_state != X.IsViewable:
                    continue
            except xerror.XError:
                continue
            info = self._info(w)
            if info and info.x <= x < info.x + info.w and info.y <= y < info.y + info.h:
                return info
        return None

    # -- input ---------------------------------------------------------------
    def _fake(self, etype: int, detail: int = 0, x: int = 0, y: int = 0) -> None:
        xtest.fake_input(self._d, etype, detail=detail, x=x, y=y)

    def move(self, x: int, y: int) -> None:
        self._fake(X.MotionNotify, 0, x, y)
        self._d.sync()
        self._last_pointer = self.pointer()

    def _button(self, button: int, down: bool) -> None:
        self._fake(X.ButtonPress if down else X.ButtonRelease, button)
        self._d.sync()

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
        b = 5 if amount > 0 else 4
        for _ in range(min(abs(amount), 50)):
            self._button(b, True)
            self._button(b, False)

    def _keycode(self, keysym: int) -> tuple[int, bool]:
        kc = self._d.keysym_to_keycode(keysym)
        if not kc:
            raise BackendError(f"no key produces keysym {keysym:#x}")
        for idx, shifted in ((0, False), (1, True)):
            if self._d.keycode_to_keysym(kc, idx) == keysym:
                return kc, shifted
        raise BackendError(f"keysym {keysym:#x} needs a modifier this backend does not drive")

    def _press(self, kc: int, down: bool) -> None:
        self._fake(X.KeyPress if down else X.KeyRelease, kc)
        (self._held.add if down else self._held.discard)(kc)

    def _tap(self, keysym: int, shifted_extra: bool = False) -> None:
        kc, shifted = self._keycode(keysym)
        shift_kc = self._d.keysym_to_keycode(XK.XK_Shift_L)
        need_shift = shifted or shifted_extra
        if need_shift:
            self._press(shift_kc, True)
        try:
            self._press(kc, True)
            self._press(kc, False)
        finally:
            if need_shift:
                self._press(shift_kc, False)
        self._d.sync()

    @staticmethod
    def _char_keysym(ch: str) -> int:
        if ch in "\n\r":
            return XK.XK_Return
        if ch == "\t":
            return XK.XK_Tab
        o = ord(ch)
        if 0x20 <= o <= 0x7E or 0xA0 <= o <= 0xFF:
            return o
        raise BackendError(f"cannot type {ch!r}: the X11 backend only types Latin-1 characters")

    def type_text(self, text: str, should_stop: StopFn, chunk: int = 2) -> int:
        typed = 0
        for i in range(0, len(text), chunk):
            if should_stop():
                break
            for ch in text[i : i + chunk]:
                self._tap(self._char_keysym(ch))
                typed += 1
            time.sleep(0.001)
        return typed

    def key(self, combo: str) -> None:
        parts = [p for p in combo.replace("-", "+").split("+") if p]
        if not parts:
            raise BackendError("empty key combination")
        *mods, main = parts
        mod_kcs = []
        for m in mods:
            name = _MOD_KEYSYMS.get(m.lower())
            if not name:
                raise BackendError(f"unknown modifier {m!r}")
            mod_kcs.append(self._d.keysym_to_keycode(XK.string_to_keysym(name)))
        low = main.lower()
        if low in _KEY_ALIASES:
            ks = XK.string_to_keysym(_KEY_ALIASES[low])
        elif len(main) == 1:
            ks = ord(main)
        elif low.startswith("f") and low[1:].isdigit():
            ks = XK.string_to_keysym("F" + low[1:])
        else:
            ks = XK.string_to_keysym(main)
        if not ks:
            raise BackendError(f"unknown key {main!r}")
        kc, shifted = self._keycode(ks)
        try:
            for m in mod_kcs:
                self._press(m, True)
            if shifted:
                self._press(self._d.keysym_to_keycode(XK.XK_Shift_L), True)
            self._press(kc, True)
            self._press(kc, False)
        finally:
            self.release_all()
        self._d.sync()

    def release_all(self) -> None:
        for kc in list(self._held):
            try:
                self._fake(X.KeyRelease, kc)
            except Exception:
                pass
            self._held.discard(kc)
        for b in (1, 2, 3):
            try:
                self._fake(X.ButtonRelease, b)
            except Exception:
                pass
        self._d.sync()

    # -- human takeover ----------------------------------------------------
    def takeover_probe(self, tolerance: int = 4) -> str | None:
        """Stop reason if the pointer is not where this backend last put it."""
        if self._last_pointer is None:
            return None
        cx, cy = self.pointer()
        lx, ly = self._last_pointer
        if abs(cx - lx) > tolerance or abs(cy - ly) > tolerance:
            return "human took over the pointer"
        return None

    def close(self) -> None:
        try:
            self.release_all()
        finally:
            self._d.close()
