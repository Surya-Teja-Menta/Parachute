"""Backend choice, key and hotkey parsing for every OS, voice endpointing, and a live Windows check."""

import sys

import pytest

from parachute import backends
from parachute.backends import macos, windows
from parachute.backends.base import BackendError
from parachute.hotkeys import HotkeyError
from parachute.hotkeys_win import parse_hotkey_win
from parachute.stt import CommandTranscriber, Endpointer, LocalWhisperTranscriber, make_transcriber

# ----------------------------------------------------------------------------- backend choice


@pytest.mark.parametrize("plat,name", [("win32", "windows"), ("darwin", "macos"), ("linux", "x11"), ("freebsd14", "x11")])
def test_platform_name(monkeypatch, plat, name):
    monkeypatch.setattr(sys, "platform", plat)
    assert backends.platform_name() == name


def test_other_os_backends_refuse_to_start_here():
    if sys.platform != "win32":
        with pytest.raises(BackendError):
            windows.WindowsBackend()
    if sys.platform != "darwin":
        with pytest.raises(BackendError):
            macos.MacBackend()


# ----------------------------------------------------------------------------- key names


def test_windows_key_combos():
    assert windows.parse_combo("ctrl+shift+t") == ([0x11, 0x10], ord("T"), False)
    assert windows.parse_combo("alt+F4") == ([0x12], 0x73, False)
    assert windows.parse_combo("Return") == ([], 0x0D, False)
    assert windows.parse_combo("super+d") == ([0x5B], ord("D"), False)
    assert windows.parse_combo("ctrl+A") == ([0x11], ord("A"), True)
    assert windows.parse_combo("ctrl+/")[1] < 0  # punctuation is resolved through the layout


@pytest.mark.parametrize("bad", ["", "hyper+x", "ctrl+nosuchkey", "ctrl+f99"])
def test_windows_key_combos_reject_nonsense(bad):
    with pytest.raises(BackendError):
        windows.parse_combo(bad)


def test_macos_key_combos():
    assert macos.parse_combo("cmd+t") == (0x100000, 17)
    assert macos.parse_combo("ctrl+alt+Return") == (0x40000 | 0x80000, 36)
    assert macos.parse_combo("shift+1") == (0x20000, 18)
    with pytest.raises(BackendError):
        macos.parse_combo("cmd+nosuchkey")


def test_windows_hotkey_specs():
    assert parse_hotkey_win("ctrl+alt+space") == (0x2 | 0x1, 0x20)
    assert parse_hotkey_win("ctrl+alt+Escape") == (0x2 | 0x1, 0x1B)
    assert parse_hotkey_win("super+shift+x") == (0x8 | 0x4, ord("X"))
    for bad in ("space", "ctrl+", "hyper+x", "ctrl+nosuchkey"):
        with pytest.raises(HotkeyError):
            parse_hotkey_win(bad)


# ----------------------------------------------------------------------------- voice


def run_levels(ep: Endpointer, levels):
    for lv in levels:
        if ep.feed(lv):
            break
    return ep


def frames(seconds, level, ep=None):
    return [level] * int(seconds / (ep or Endpointer()).frame_s)


def test_endpointer_hears_a_sentence_then_stops_after_the_pause():
    ep = Endpointer()
    run_levels(ep, frames(0.4, 0.002) + frames(1.2, 0.1) + frames(1.5, 0.002))
    assert ep.started and ep.done and ep.reason == "end of speech"


def test_endpointer_ignores_a_steady_noisy_room():
    ep = Endpointer(wait_s=3)
    run_levels(ep, frames(5, 0.02))  # loud fan, but constant: the noise floor rises to meet it
    assert not ep.started and ep.reason == "no speech"


def test_endpointer_gives_up_when_nobody_speaks():
    ep = Endpointer(wait_s=2)
    run_levels(ep, frames(5, 0.001))
    assert not ep.started and ep.done and ep.reason == "no speech"


def test_endpointer_ignores_a_click():
    ep = Endpointer(wait_s=3)
    run_levels(ep, frames(0.4, 0.002) + [0.5] + frames(5, 0.002))
    assert not ep.started


def test_endpointer_pause_inside_a_sentence_does_not_cut_it_off():
    ep = Endpointer()
    run_levels(ep, frames(0.4, 0.002) + frames(1, 0.1) + frames(0.5, 0.002) + frames(1, 0.1) + frames(1.2, 0.002))
    assert ep.done and ep.reason == "end of speech"
    assert ep._t > 3.0  # it kept listening through the half-second gap


def test_endpointer_caps_a_monologue():
    ep = Endpointer(max_s=3)
    run_levels(ep, frames(0.4, 0.002) + frames(10, 0.1))
    assert ep.done and ep.reason == "too long"


def test_make_transcriber_picks_the_right_kind():
    assert isinstance(make_transcriber("local"), LocalWhisperTranscriber)
    t = make_transcriber("local:small.en")
    assert isinstance(t, LocalWhisperTranscriber) and t.model_name == "small.en"
    assert isinstance(make_transcriber("my-stt --flag"), CommandTranscriber)


def test_local_voice_says_what_to_install_when_packages_are_missing(monkeypatch):
    import builtins

    real = builtins.__import__

    def fake(name, *a, **k):
        if name in ("faster_whisper", "sounddevice"):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", fake)
    with pytest.raises(RuntimeError, match=r"parachute-agent\[voice\]"):
        LocalWhisperTranscriber().listen()


def test_voice_ask_turns_speech_into_a_task_and_survives_failures():
    from parachute.daemon import voice_ask

    said = []

    class Heard:
        def listen(self):
            return "  scroll down  "

    class Broken:
        def listen(self):
            raise RuntimeError("no microphone")

    assert voice_ask(Heard(), said.append)() == "scroll down"
    assert voice_ask(Broken(), said.append)() is None
    assert any("could not listen" in s for s in said)


# ----------------------------------------------------------------------------- live Windows


@pytest.fixture(scope="module")
def b():
    if sys.platform != "win32":
        pytest.skip("Windows only")
    be = backends.open_backend()
    yield be
    be.close()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
class TestWindowsLive:
    def test_screen_and_screenshot(self, b):
        w, h = b.screen_size()
        assert w >= 640 and h >= 480
        img = b.screenshot()
        assert img.mode == "RGB" and img.size == (w, h)

    def test_windows_and_active_window(self, b):
        ws = b.windows()
        assert ws and all(x.w > 0 and x.h > 0 and x.title for x in ws)
        top = b.window_at(ws[0].x + ws[0].w // 2, ws[0].y + ws[0].h // 2)
        assert top is not None

    def test_pointer_moves_and_takeover_is_noticed(self, b):
        start = b.pointer()
        try:
            b.move(start[0] + 5, start[1] + 5)
            assert b.pointer() == (start[0] + 5, start[1] + 5)
            assert b.takeover_probe() is None
            windows.user32.SetCursorPos(start[0] + 60, start[1] + 60)  # a human nudges the mouse
            assert b.takeover_probe() == "human took over the pointer"
        finally:
            windows.user32.SetCursorPos(*start)

    def test_typing_honours_stop(self, b):
        calls = {"n": 0}

        def stop():
            calls["n"] += 1
            return True

        assert b.type_text("hello", stop, chunk=2) == 0  # stop first: nothing is typed

    def test_bad_keys_are_rejected_before_anything_is_sent(self, b):
        with pytest.raises(BackendError):
            b.key("ctrl+nosuchkey")


def test_odd_characters_do_not_crash_a_legacy_console():
    import io

    from parachute.cli import _harden_streams

    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="cp1252")
    _harden_streams(out)
    print("window: zero\u200bwidth \U0001f680", file=out, flush=True)  # would raise UnicodeEncodeError before
    assert b"window: zero" in raw.getvalue()
