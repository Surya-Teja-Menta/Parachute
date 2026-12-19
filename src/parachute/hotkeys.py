"""Global hotkeys on X11 (XGrabKey), so stop is one keystroke away from anywhere."""

from __future__ import annotations

import select
import threading
from collections.abc import Callable

try:
    from Xlib import XK, X
    from Xlib import display as xdisplay
    from Xlib import error as xerror
except ImportError:  # pragma: no cover
    xdisplay = None


class HotkeyError(RuntimeError):
    pass


_MODS = {"ctrl": 4, "control": 4, "shift": 1, "alt": 8, "super": 64, "win": 64, "meta": 8}
_IGNORED = 2 | 16  # Caps Lock, Num Lock: a hotkey must work with them on or off


def parse_hotkey(spec: str) -> tuple[int, str]:
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if len(parts) < 2:
        raise HotkeyError(f"hotkey {spec!r} needs at least one modifier, e.g. ctrl+alt+space")
    mask = 0
    for m in parts[:-1]:
        if m not in _MODS:
            raise HotkeyError(f"unknown modifier {m!r} in {spec!r} (use ctrl, alt, shift, super)")
        mask |= _MODS[m]
    key = parts[-1]
    return mask, {"esc": "Escape", "escape": "Escape", "space": "space", "enter": "Return"}.get(key, key)


class HotkeyListener:
    def __init__(self, bindings: dict[str, Callable[[], None]], display: str | None = None) -> None:
        if xdisplay is None:  # pragma: no cover
            raise HotkeyError("python-xlib is not installed: pip install 'parachute-agent[x11]'")
        self.bindings, self.display = bindings, display
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._err: str | None = None
        self._t: threading.Thread | None = None

    def start(self) -> None:
        self._t = threading.Thread(target=self._loop, name="parachute-hotkeys", daemon=True)
        self._t.start()
        self._ready.wait(5)
        if self._err:
            raise HotkeyError(self._err)

    def close(self) -> None:
        self._stop.set()
        if self._t:
            self._t.join(2)

    def _loop(self) -> None:
        try:
            d = xdisplay.Display(self.display)
        except Exception as e:
            self._err = f"cannot open display for hotkeys: {e}"
            self._ready.set()
            return
        root = d.screen().root
        table: dict[tuple[int, int], Callable[[], None]] = {}
        refused: list[str] = []
        try:
            for spec, fn in self.bindings.items():
                mask, name = parse_hotkey(spec)
                ks = XK.string_to_keysym(name)
                kc = d.keysym_to_keycode(ks) if ks else 0
                if not kc:
                    raise HotkeyError(f"no key named {name!r} in {spec!r}")
                table[(kc, mask)] = fn
                for extra in (0, 2, 16, 2 | 16):
                    root.grab_key(
                        kc, mask | extra, True, X.GrabModeAsync, X.GrabModeAsync,
                        onerror=lambda err, _s=spec: refused.append(_s),
                    )
            d.sync()
        except HotkeyError as e:
            self._err = str(e)
        if refused and not self._err:
            self._err = f"another program already owns hotkey {refused[0]!r}; choose a different one"
        self._ready.set()
        if self._err:
            d.close()
            return
        try:
            while not self._stop.is_set():
                r, _, _ = select.select([d.fileno()], [], [], 0.1)
                while r and d.pending_events():
                    ev = d.next_event()
                    if ev.type == X.KeyPress:
                        fn = table.get((ev.detail, ev.state & ~_IGNORED & 0xFF))
                        if fn:
                            try:
                                fn()
                            except Exception:  # a broken callback must not kill the listener
                                pass
        except xerror.ConnectionClosedError:  # pragma: no cover
            pass
        finally:
            try:
                d.close()
            except Exception:
                pass
