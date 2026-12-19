from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

FIXTURE = str(Path(__file__).parent / "fixture_app.py")


def _have_x() -> bool:
    if not shutil.which("Xvfb"):
        return False
    try:
        import Xlib  # noqa: F401
    except ImportError:
        return False
    return True


@pytest.fixture(scope="session")
def xdisplay():
    """A real X server (Xvfb), 800x600, 24-bit, no window manager."""
    if not _have_x():
        pytest.skip("needs Xvfb and python-xlib")
    num = 90 + (os.getpid() % 500)
    name = f":{num}"
    proc = subprocess.Popen(
        ["Xvfb", name, "-screen", "0", "800x600x24", "-nolisten", "tcp"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    sock = Path(f"/tmp/.X11-unix/X{num}")
    for _ in range(100):
        if sock.exists():
            break
        time.sleep(0.05)
    else:
        proc.kill()
        pytest.skip("Xvfb did not start")
    old = os.environ.get("DISPLAY")
    os.environ["DISPLAY"] = name
    yield name
    proc.terminate()
    proc.wait(5)
    if old is None:
        os.environ.pop("DISPLAY", None)
    else:
        os.environ["DISPLAY"] = old


class App:
    def __init__(self, log: Path, proc: subprocess.Popen) -> None:
        self.log, self.proc = log, proc

    def events(self) -> list[str]:
        time.sleep(0.15)  # let the app process queued X events
        return [ln for ln in self.log.read_text().splitlines() if ln != "ready"]

    def stop(self) -> None:
        self.proc.kill()
        self.proc.wait(5)


@pytest.fixture
def start_app(xdisplay, tmp_path):
    apps: list[App] = []

    def _start(cls="Fixture", title="Fixture", geom="0,0,400,300", color="40,40,160") -> App:
        log = tmp_path / f"{cls}-{len(apps)}.log"
        log.write_text("")
        proc = subprocess.Popen(
            [sys.executable, FIXTURE, "--log", str(log), "--cls", cls, "--title", title, "--geom", geom, "--color", color],
            env={**os.environ, "DISPLAY": xdisplay},
        )
        for _ in range(100):
            if "ready" in log.read_text():
                break
            time.sleep(0.05)
        else:
            proc.kill()
            pytest.fail("fixture app did not start")
        time.sleep(0.2)
        app = App(log, proc)
        apps.append(app)
        return app

    yield _start
    for a in apps:
        a.stop()
