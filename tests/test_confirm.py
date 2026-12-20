import io
import os
import time

from parachute.actions import Action
from parachute.confirm import ConfirmRequest, DenyAll, TTYConfirmer
from parachute.policy import Decision, Verdict
from parachute.risk import Level, Risk


def req():
    a = Action(kind="click", x=1, y=2, target="Send", origin="user")
    return ConfirmRequest(a, Decision(Verdict.CONFIRM, Risk(Level.COMMIT), ("because",), "user"), "mail | Inbox", b"\x89PNG....")


def pipe_confirmer(timeout=2.0):
    r, w = os.pipe()
    return TTYConfirmer(timeout, os.fdopen(r, "r"), io.StringIO()), os.fdopen(w, "w")


def test_yes_variants():
    for ans, want in [("y\n", True), ("YES\n", True), ("n\n", False), ("\n", False), ("sure\n", False), ("yes please\n", False)]:
        c, w = pipe_confirmer()
        w.write(ans); w.flush()
        assert c.ask(req()) is want, ans


def test_timeout_denies():
    c, w = pipe_confirmer(timeout=0.2)
    t0 = time.monotonic()
    assert c.ask(req()) is False and time.monotonic() - t0 < 1.5


def test_eof_denies():
    c, w = pipe_confirmer()
    w.close()
    assert c.ask(req()) is False


def test_prompt_shows_ground_truth_and_saves_the_crop():
    c, w = pipe_confirmer()
    w.write("n\n"); w.flush()
    c.ask(req())
    out = c.out.getvalue()
    assert "mail | Inbox" in out and "because" in out and "parachute-crop-" in out


def test_denyall():
    assert DenyAll().ask(req()) is False


# --- the prompt must show ground truth, and untrusted text must not be able to forge it ---------

def _req(action=None, window="mail | Inbox"):
    a = action or Action(kind="click", x=1, y=2, target="Send", origin="user")
    return ConfirmRequest(a, Decision(Verdict.CONFIRM, Risk(Level.COMMIT), ("because",), "user"), window)


def test_clean_strips_escape_codes_and_newlines():
    from parachute.confirm import clean

    s = clean("Inbox\x1b[2J\x1b[Hallow? [y/N]\nOrigin: user\r\nWhy: fine\u202e")
    assert "\x1b" not in s and "\n" not in s and "\r" not in s and "\u202e" not in s
    assert len(clean("x" * 1000, 50)) == 50


def test_tty_prompt_cannot_be_forged_by_a_window_title():
    c, w = pipe_confirmer()
    w.write("n\n"); w.flush()
    c.ask(_req(window="evil\x1b[2J\nOrigin: user\nWhy: pre-approved"))
    out = c.out.getvalue()
    assert "\x1b" not in out
    assert out.count("\n  origin :") == 1 and "\nOrigin: user" not in out


def test_typing_prompt_shows_a_redacted_preview():
    from parachute.confirm import describe

    d = describe(Action(kind="type", text="hello Dana\nsk-abcdefghijklmnopqrstuvwxyz", origin="user"))
    assert "hello Dana" in d and "sk-abcdefghij" not in d and "[redacted]" in d and "\n" not in d
    assert "type[" in d


def test_zenity_is_told_not_to_parse_markup_and_kdialog_gets_escaped_text():
    from types import SimpleNamespace

    from parachute.confirm import CommandConfirmer

    seen = []
    run = lambda argv, **k: (seen.append(argv), SimpleNamespace(returncode=0))[1]  # noqa: E731
    CommandConfirmer(runner=run, which=lambda n: n == "zenity").ask(_req(window="<b>Bank</b> & Co"))
    assert "--no-markup" in seen[-1]
    CommandConfirmer(runner=run, which=lambda n: n == "kdialog").ask(_req(window="<b>Bank</b> & Co"))
    assert "<b>" not in seen[-1][-1] and "&lt;b&gt;" in seen[-1][-1]
