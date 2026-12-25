"""Platform backends. ``open_backend`` picks the right one for this machine."""

from __future__ import annotations

import sys

from .base import Backend, BackendError, WindowInfo

__all__ = ["Backend", "BackendError", "WindowInfo", "open_backend", "platform_name"]


def platform_name() -> str:
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "x11"


def open_backend(display: str | None = None) -> Backend:
    """Open the backend for the current OS (``display`` only means something on X11)."""
    name = platform_name()
    if name == "windows":
        from .windows import WindowsBackend

        return WindowsBackend(display)
    if name == "macos":
        from .macos import MacBackend

        return MacBackend(display)
    from .x11 import X11Backend

    return X11Backend(display)
