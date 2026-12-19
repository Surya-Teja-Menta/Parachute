import json

import pytest

from parachute.actions import ActionError, extract_json, parse_action, parse_reply, rescale

SIZE = (800, 600)


@pytest.mark.parametrize("bad", [
    {"kind": "click", "x": -1, "y": 0}, {"kind": "click", "x": 800, "y": 0}, {"kind": "click", "x": "a", "y": 0},
    {"kind": "click", "x": True, "y": 0}, {"kind": "click", "x": float("nan"), "y": 0}, {"kind": "teleport"},
    {"kind": "type", "text": ""}, {"kind": "type", "text": "x" * 2001}, {"kind": "key", "keys": "ctrl+;rm"},
    {"kind": "wait", "seconds": 99}, {"kind": "scroll", "x": 1, "y": 1, "amount": 0}, {"kind": "drag", "x": 1, "y": 1},
    "click", None, {"kind": "click", "x": 1, "y": 1, "target": 5},
])
def test_rejects_malformed(bad):
    with pytest.raises(ActionError):
        parse_action(bad, SIZE)


def test_accepts_and_defaults():
    a = parse_action({"kind": "click", "x": 10.4, "y": 599, "why": "user", "evidence": "q"}, SIZE)
    assert (a.x, a.y, a.origin) == (10, 599, "user")
    assert parse_action({"kind": "click", "x": 1, "y": 1}, SIZE).origin == "unknown"
    assert parse_action({"kind": "click", "x": 1, "y": 1, "why": "root"}, SIZE).origin == "unknown"


def test_reply_parsing_tolerates_fences_and_prose_but_not_floods():
    txt = 'Sure!\n```json\n' + json.dumps({"actions": [{"kind": "done"}]}) + '\n```'
    assert parse_reply(txt, SIZE).done
    with pytest.raises(ActionError):
        parse_reply(json.dumps({"actions": [{"kind": "wait"}] * 6}), SIZE)
    with pytest.raises(ActionError):
        extract_json("no json here")
    assert extract_json('noise {bad json} {"a": 1}') == {"a": 1}


def test_rescale_roundtrip():
    a = parse_action({"kind": "drag", "x": 10, "y": 20, "x2": 30, "y2": 40}, SIZE)
    r = rescale(a, 2.0)
    assert (r.x, r.y, r.x2, r.y2) == (20, 40, 60, 80)
    assert rescale(a, 1.0) is a
