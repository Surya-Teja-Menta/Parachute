"""Streaming must change *when* actions run, never *whether* they are allowed."""

import json

import pytest

from parachute.actionstream import ActionStream
from parachute.backends.mock import MockBackend
from parachute.confirm import DenyAll
from parachute.providers.base import ProviderError
from parachute.providers.scripted import ScriptedProvider
from parachute.settle import wait_stable
from tests.test_agent_mock import DONE, acts, mk

CLICK = {"kind": "click", "x": 5, "y": 5, "why": "user", "evidence": "click here"}


def feed_all(text, size):
    s, out = ActionStream(), []
    for i in range(0, len(text), size):
        out += s.feed(text[i : i + size])
    return s, out


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
def test_actionstream_same_result_for_any_chunking(size):
    reply = json.dumps({"note": "x", "actions": [CLICK, {"kind": "type", "text": 'he said "}" and \\ {', "why": "user", "evidence": "q"}], "done": False})
    s, out = feed_all(reply, size)
    assert [d["kind"] for d in out] == ["click", "type"] and out[1]["text"] == 'he said "}" and \\ {'
    assert s.error is None


def test_actionstream_yields_first_action_before_second_arrives():
    a = json.dumps(CLICK)
    s = ActionStream()
    assert s.feed('{"actions": [' + a + ", ") == [CLICK]
    assert s.feed('{"kind": "wa') == []


def test_actionstream_garbage_and_fenced_json_do_not_crash():
    s, out = feed_all("sure! ```json\n" + json.dumps({"actions": [CLICK]}) + "\n```", 5)
    assert len(out) == 1
    s, out = feed_all("not json at all {{{ ]]]", 3)
    assert out == []


def test_actions_run_as_they_stream_and_policy_still_applies(tmp_path):
    send = {"kind": "click", "x": 9, "y": 9, "target": "Send", "why": "screen"}
    ag, b, *_ = mk(tmp_path, [{"actions": [CLICK, send, {"kind": "click", "x": 1, "y": 1, "why": "user", "evidence": "click here"}]}, DONE])
    res = ag.run("click here")
    assert res.status == "done"
    assert ("click", 5, 5, 1, 1) in b.calls          # first action ran
    assert ("click", 9, 9, 1, 1) not in b.calls      # the commit click was refused
    assert ("click", 1, 1, 1, 1) not in b.calls      # and nothing after the refusal ran


def test_streamed_actions_cannot_exceed_batch_limit(tmp_path):
    many = {"actions": [{**CLICK, "x": i, "y": i} for i in range(9)]}
    ag, b, *_ = mk(tmp_path, [many, DONE])
    ag.run("click here")
    assert len([c for c in acts(b) if c[0] == "click"]) == 5


def test_stream_cut_after_first_action_keeps_it_and_continues(tmp_path):
    first = json.dumps(CLICK)
    seq = iter([None, DONE])

    class Cut(ScriptedProvider):
        n = 0

        def stream(self, system, user_text, image, media_type="image/png"):
            Cut.n += 1
            if Cut.n == 1:
                yield '{"actions": [' + first + ", "
                raise ProviderError("stream stalled or dropped: TimeoutError")
            yield from super().stream(system, user_text, image, media_type)

    ag, b, *_ = mk(tmp_path, [DONE])
    ag.provider = Cut([DONE])
    res = ag.run("click here")
    assert ("click", 5, 5, 1, 1) in b.calls and res.status == "done"
    del seq


def test_error_before_any_action_halts_cleanly(tmp_path):
    class Dead(ScriptedProvider):
        def stream(self, *a, **k):
            raise ProviderError("HTTP 503")
            yield ""

    ag, *_ = mk(tmp_path, [])
    ag.provider = Dead([])
    assert ag.run("x").status == "error"


def test_timing_records_are_written(tmp_path):
    ag, _, _, audit = mk(tmp_path, [{"actions": [CLICK]}, DONE])
    ag.run("click here")
    rows = [json.loads(line) for line in audit.path.read_text().splitlines()]
    t = [r["data"] for r in rows if r["kind"] == "step_timing"]
    assert t and "model_first_action_ms" in t[0] and "capture_ms" in t[0] and "step_total_ms" in t[0]


def test_stop_during_stream_prevents_later_actions(tmp_path):
    ag, b, *_ = mk(tmp_path, [{"actions": [CLICK, CLICK]}, DONE])
    calls = {"n": 0}

    def probe():
        calls["n"] += 1
        return "stop" if calls["n"] > 3 else None

    ag.stop.add_probe(probe)
    res = ag.run("click here")
    assert res.status == "stopped" and len([c for c in acts(b) if c[0] == "click"]) < 2


def test_settle_returns_early_when_screen_is_static():
    b = MockBackend()
    sleeps = []
    _, waited, ok = wait_stable(b, 5.0, 0.05, sleep=sleeps.append)
    assert ok and len(sleeps) == 1  # one poll interval, not five seconds


def test_settle_gives_up_at_max_for_a_changing_screen():
    class Flicker(MockBackend):
        n = 0

        def screenshot(self):
            from PIL import Image
            Flicker.n += 1
            return Image.new("RGB", (64, 48), (Flicker.n * 40 % 256, 0, 0))

    t = {"v": 0.0}

    def clock():
        return t["v"]

    def sleep(s):
        t["v"] += s

    _, waited, ok = wait_stable(Flicker(), 0.3, 0.05, sleep=sleep, clock=clock)
    assert not ok and waited >= 0.3


def test_dry_run_still_executes_nothing_when_streaming(tmp_path):
    ag, b, *_ = mk(tmp_path, [{"actions": [CLICK]}], mode="dry-run")
    assert ag.run("click here").status == "dry-run" and acts(b) == []


def test_confirmer_denial_is_honoured_mid_stream(tmp_path):
    submit = {"kind": "click", "x": 9, "y": 9, "target": "Send", "why": "user", "evidence": "click Send"}
    ag, b, *_ = mk(tmp_path, [{"actions": [submit]}, DONE], confirmer=DenyAll())
    ag.run("click Send")
    assert ("click", 9, 9, 1, 1) not in b.calls
