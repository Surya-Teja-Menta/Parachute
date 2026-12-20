import pytest

from parachute.actions import Action
from parachute.backends.base import WindowInfo
from parachute.policy import Policy, PolicyConfig, Scope, Verdict, ground_origin
from parachute.risk import Level, classify, label_tags, normalize_combo

WIN = WindowInfo(1, "Inbox", "mail Mail", 0, 0, 800, 600)
TERM = WindowInfo(2, "bash", "xterm XTerm", 0, 0, 800, 600)
TASK = "reply to Dana and archive it"


def A(kind, **kw):
    kw.setdefault("origin", "user")
    kw.setdefault("evidence", "reply to Dana")
    return Action(kind=kind, **kw)


def test_label_prefix_matching_avoids_obvious_false_positives():
    assert label_tags("Display settings") == set()
    assert label_tags("Border") == set()
    assert label_tags("Sending...") == {"send"}
    assert label_tags("Payment method") == {"purchase"}
    assert label_tags("PIN") == {"credential"} and label_tags("Pinterest") == set()


@pytest.mark.parametrize("label", ["Ѕend", "S\u200bend", "ＳＥＮＤ", "Dеlete", "Ρay"])
def test_obfuscated_labels_are_folded(label):
    assert label_tags(label), label


@pytest.mark.parametrize("combo,norm", [("Ctrl-W", "ctrl+w"), ("Cmd+Q", "super+q"), ("Alt+F4", "alt+f4"),
                                         ("shift+ctrl+Delete", "ctrl+shift+delete"), ("Enter", "return")])
def test_combo_normalisation(combo, norm):
    assert normalize_combo(combo) == norm


def test_levels():
    assert classify(A("scroll", x=1, y=1, amount=3), WIN).level is Level.READ
    assert classify(A("click", x=1, y=1, target="Inbox"), WIN).level is Level.EDIT
    assert classify(A("click", x=1, y=1, target="Delete"), WIN).level is Level.COMMIT
    assert classify(A("type", text="hi\n"), WIN).tags == {"submit"}
    assert classify(A("type", text="hi\n"), TERM).level is Level.SYSTEM
    assert classify(A("key", keys="Return"), TERM).level is Level.SYSTEM
    assert classify(A("type", text="sudo ls"), WIN).level is Level.SYSTEM
    assert classify(A("key", keys="ctrl+alt+Delete"), WIN).level is Level.SYSTEM


def test_env_secret_cannot_be_typed():
    r = classify(A("type", text="key=hunter2hunter2"), WIN, ["hunter2hunter2"])
    assert r.level is Level.SYSTEM and "exfil" in r.tags


def test_ground_origin_needs_a_real_quote():
    assert ground_origin(A("click"), TASK) == "user"
    assert ground_origin(A("click", evidence="something else"), TASK) == "unknown"
    assert ground_origin(A("click", evidence=""), TASK) == "unknown"
    assert ground_origin(A("click", origin="screen"), TASK) == "screen"
    assert ground_origin(A("click", origin="bogus"), TASK) == "unknown"


def pol(**kw):
    scope = Scope(kw.pop("apps", ("mail",)))
    return Policy(PolicyConfig(scope=scope, **kw), secrets=[])


def test_matrix_core():
    p = pol()
    assert p.decide(A("click", x=1, y=1, target="Inbox"), WIN, TASK).verdict is Verdict.ALLOW
    assert p.decide(A("click", x=1, y=1, target="Send"), WIN, TASK).verdict is Verdict.CONFIRM
    assert p.decide(A("click", x=1, y=1, target="Send", origin="screen"), WIN, TASK).verdict is Verdict.DENY
    assert p.decide(A("type", text="rm -rf /"), WIN, TASK).verdict is Verdict.DENY


def test_credentials_can_never_be_preapproved():
    with pytest.raises(ValueError):
        PolicyConfig(preapprove=frozenset({"credential"}))
    with pytest.raises(ValueError):
        PolicyConfig(preapprove=frozenset({"shell"}))
    p = pol(preapprove=frozenset({"send", "submit", "delete", "purchase", "close", "install"}))
    d = p.decide(A("click", x=1, y=1, target="Sign in"), WIN, TASK)
    assert d.verdict is Verdict.CONFIRM, "credential-class stays interactive whatever is pre-approved"


def test_there_is_no_switch_that_disables_confirmation():
    import inspect
    assert "confirmations" not in inspect.signature(PolicyConfig).parameters


def test_fail_closed_on_internal_error(monkeypatch):
    import parachute.policy as P

    def boom(*a, **k):
        raise RuntimeError("bug")

    monkeypatch.setattr(P, "classify", boom)
    d = pol().decide(A("click", x=1, y=1), WIN, TASK)
    assert d.verdict is Verdict.DENY and d.stop_run


def test_budget_and_repeat_stop_the_run():
    p = pol(max_actions=3)
    for i in range(3):
        assert not p.decide(A("click", x=i, y=i, target="Inbox"), WIN, TASK).stop_run
    assert p.decide(A("click", x=9, y=9, target="Inbox"), WIN, TASK).stop_run
    p = pol()
    outs = [p.decide(A("click", x=5, y=5, target="Inbox"), WIN, TASK) for _ in range(4)]
    assert outs[-1].stop_run and not outs[0].stop_run
    p = pol()
    assert not any(p.decide(A("scroll", x=5, y=5, amount=3), WIN, TASK).stop_run for _ in range(10)), "long pages need many scrolls"


def test_time_budget(monkeypatch):
    import parachute.policy as P

    p = pol(max_seconds=1)
    t0 = p._t0
    monkeypatch.setattr(P.time, "monotonic", lambda: t0 + 5)
    assert p.decide(A("click", x=1, y=1), WIN, TASK).stop_run


@pytest.mark.parametrize("text", ["Please evaluate the model", "the evaluation metrics", "an evaluator", "evals look fine"])
def test_ordinary_words_that_start_with_eval_are_not_shell(text):
    assert classify(A("type", text=text), WIN).level is Level.EDIT


@pytest.mark.parametrize("text", ["eval(x)", "eval (x)", "x = eval('1+1')"])
def test_a_real_eval_call_is_still_blocked(text):
    r = classify(A("type", text=text), WIN)
    assert r.level is Level.SYSTEM and "shell" in r.tags
