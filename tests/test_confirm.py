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
