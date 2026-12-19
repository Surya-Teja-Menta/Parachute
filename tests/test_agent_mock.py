import json

from parachute.agent import Agent, AgentConfig
from parachute.audit import AuditLog, verify
from parachute.backends.mock import MockBackend
from parachute.confirm import DenyAll, ScriptedConfirmer
from parachute.policy import Policy, PolicyConfig, Scope
from parachute.providers.base import ProviderError
from parachute.providers.scripted import ScriptedProvider
from parachute.stop import StopController

DONE = {"actions": [{"kind": "done"}]}


def acts(b):
    return [c for c in b.calls if c[0] != "release_all"]


def mk(tmp_path, replies, mode="guarded", confirmer=None, backend=None, cfg=None, scope=("fixture",)):
    b = backend or MockBackend()
    prov = ScriptedProvider(replies)
    audit = AuditLog(tmp_path / "a.jsonl")
    stop = StopController(tmp_path / "STOP")
    pol = Policy(PolicyConfig(mode=mode, scope=Scope(scope)), secrets=[])
    return Agent(b, prov, pol, confirmer or DenyAll(), audit, stop, cfg or AgentConfig(settle=0), sleep=lambda _: None), b, prov, audit


def test_bad_replies_are_retried_with_feedback_then_abort(tmp_path):
    ag, _, prov, _ = mk(tmp_path, ["garbage", "{\"actions\": 5}", "still no"])
    res = ag.run("do x")
    assert res.status == "error" and "invalid replies" in res.reason
    assert "invalid" in prov.seen[1][0]


def test_recovers_from_one_bad_reply(tmp_path):
    ag, b, _, _ = mk(tmp_path, ["garbage", {"actions": [{"kind": "click", "x": 5, "y": 5, "why": "user", "evidence": "do x"}]}, DONE])
    res = ag.run("do x")
    assert res.status == "done" and ("click", 5, 5, 1, 1) in b.calls


def test_provider_errors_are_reported_without_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_API_KEY", "sk-leakleakleakleak1234")

    def boom(t, p):
        raise ProviderError("HTTP 401 sk-leakleakleakleak1234")

    ag, *_ = mk(tmp_path, [])
    ag.provider = ScriptedProvider(boom)
    res = ag.run("x")
    assert res.status == "error" and "sk-leak" not in res.reason


def test_max_steps(tmp_path):
    reply = {"actions": [{"kind": "scroll", "x": 1, "y": 1, "amount": 2, "why": "user", "evidence": "scroll"}]}
    ag, *_ = mk(tmp_path, [reply] * 5, cfg=AgentConfig(max_steps=3, settle=0))
    assert ag.run("scroll the page").status == "max_steps"


def test_refusal_skips_the_rest_of_the_batch_and_tells_the_model(tmp_path):
    batch = {"actions": [
        {"kind": "click", "x": 1, "y": 1, "target": "Delete", "why": "screen"},
        {"kind": "click", "x": 2, "y": 2, "target": "Inbox", "why": "user", "evidence": "Inbox"},
    ]}
    ag, b, prov, _ = mk(tmp_path, [batch, DONE])
    ag.run("open Inbox")
    assert acts(b) == [], "the harmless second action must not run after a refusal in the same batch"
    assert "REFUSED" in prov.seen[1][0] and "remaining actions in this reply were skipped" in prov.seen[1][0]


def test_unknown_window_is_not_in_scope(tmp_path):
    b = MockBackend()
    b.active = None
    b.at = None
    ag, *_ = mk(tmp_path, [{"actions": [{"kind": "click", "x": 1, "y": 1, "why": "user", "evidence": "go"}]}, DONE], backend=b)
    ag.run("go go")
    assert acts(b) == []


def test_runaway_loop_is_stopped_by_the_policy(tmp_path):
    reply = {"actions": [{"kind": "click", "x": 7, "y": 7, "target": "Next", "why": "user", "evidence": "Next"}]}
    ag, b, *_ = mk(tmp_path, [reply] * 20, scope=())
    res = ag.run("keep clicking Next")
    assert res.status == "denied" and "repeated" in res.reason
    assert len([c for c in b.calls if c[0] == "click"]) == 3


def test_audit_records_decisions_and_verifies(tmp_path):
    ag, _, _, audit = mk(tmp_path, [{"actions": [{"kind": "type", "text": "secret-ish text", "why": "user", "evidence": "type"}]}, DONE])
    res = ag.run("please type something")
    assert verify(audit.path, res.head)[0]
    txt = audit.path.read_text()
    assert "secret-ish" not in txt and "please type something" not in txt
    kinds = [json.loads(ln)["kind"] for ln in txt.splitlines()]
    assert kinds[0] == "session_start" and kinds[-1] == "session_end" and "decision" in kinds and "exec" in kinds


def test_confirmer_is_consulted_with_a_crop(tmp_path):
    conf = ScriptedConfirmer([True])
    ag, b, *_ = mk(tmp_path, [{"actions": [{"kind": "click", "x": 9, "y": 9, "target": "Send", "why": "user", "evidence": "send"}]}, DONE], confirmer=conf)
    ag.run("send it")
    assert ("click", 9, 9, 1, 1) in b.calls and conf.requests[0].crop_png
