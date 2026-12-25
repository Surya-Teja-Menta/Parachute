"""Config, recipes, shorthand, init, scope defaults, desktop confirm, hotkeys and the daemon."""

import os
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from parachute import cli, config, setup
from parachute.actions import Action
from parachute.backends.base import WindowInfo
from parachute.backends.mock import MockBackend
from parachute.confirm import CommandConfirmer, ConfirmRequest
from parachute.daemon import Daemon
from parachute.hotkeys import HotkeyError, parse_hotkey
from parachute.policy import Decision, Verdict
from parachute.risk import Level, Risk

PY = [sys.executable, "-m", "parachute.cli"]


def run(args, env=None, **kw):
    return subprocess.run(PY + args, capture_output=True, text=True, env={**os.environ, **(env or {})}, **kw)


# ---- config ---------------------------------------------------------------
def test_config_roundtrip_and_permissions(tmp_path):
    posix = sys.platform != "win32"
    data = {"provider": {"chain": "anthropic=m1,ollama=m2"}, "defaults": {"live": True, "app": ["a b", 'q"x']},
            "recipes": {"weekly": 'open "report" \\ done'}}
    p = config.save(data, tmp_path / "c.toml")
    assert config.load(p) == data
    if posix:
        assert (p.stat().st_mode & 0o777) == 0o600


@pytest.mark.parametrize("body,msg", [
    ("[nope]\nx=1", "unknown section"),
    ("[defaults]\nbogus=1", "unknown key"),
    ("[recipes]\na=1", "recipe must be a string"),
    ("[defaults\n", "cannot read"),
])
def test_config_rejects_bad_files(tmp_path, body, msg):
    (tmp_path / "c.toml").write_text(body)
    with pytest.raises(ValueError, match=msg):
        config.load(tmp_path / "c.toml")


def test_config_cannot_disable_confirmations(tmp_path):
    for key in ("confirmations", "no_confirm", "yolo"):
        (tmp_path / "c.toml").write_text(f"[defaults]\n{key} = true\n")
        with pytest.raises(ValueError):
            config.load(tmp_path / "c.toml")


def test_config_preapprove_still_filtered_by_policy():
    from parachute.policy import PolicyConfig

    with pytest.raises(ValueError):
        PolicyConfig(preapprove=frozenset({"credential"}))


# ---- recipes / shorthand ----------------------------------------------------
def test_recipe_expansion():
    conf = {"recipes": {"inbox": "scroll down 3"}}
    assert cli.expand_recipes("@inbox", conf) == "scroll down 3"
    assert cli.expand_recipes("@inbox twice", conf) == "scroll down 3 twice"
    assert cli.expand_recipes("plain", conf) == "plain"
    with pytest.raises(ValueError, match="no recipe"):
        cli.expand_recipes("@missing", conf)


def test_recipe_cli_add_list_rm(tmp_path):
    env = {"PARACHUTE_HOME": str(tmp_path)}
    assert run(["recipe", "add", "morning", "scroll down 2"], env).returncode == 0
    assert "@morning: scroll down 2" in run(["recipe", "list"], env).stdout
    assert run(["recipe", "add", "bad name!", "x"], env).returncode == 1
    assert run(["recipe", "rm", "morning"], env).returncode == 0
    assert run(["recipe", "rm", "morning"], env).returncode == 1


def test_shorthand_runs_a_task_without_the_run_word(tmp_path):
    r = run(["x", "--provider", "openai-compatible", "--model", "m", "--base-url", "http://example.com/v1"],
            {"PARACHUTE_HOME": str(tmp_path), "DISPLAY": os.environ.get("DISPLAY", ":0")})
    assert r.returncode == 1 and "cleartext" in r.stderr   # it reached the `run` path


def test_config_supplies_the_provider(tmp_path):
    config.save({"provider": {"chain": "openai-compatible=m", "base_url": "http://example.com/v1"}}, tmp_path / "config.toml")
    r = run(["do something"], {"PARACHUTE_HOME": str(tmp_path), "DISPLAY": os.environ.get("DISPLAY", ":0")})
    assert "cleartext" in r.stderr    # base_url came from the config file


# ---- init -----------------------------------------------------------------
def test_detect_finds_keys_and_local_servers():
    env = {"OPENAI_API_KEY": "sk-x" * 5}
    probe = lambda url, h: {"models": []} if "11434" in url else None  # noqa: E731
    assert setup.detect(env, probe) == ["openai", "ollama"]
    assert setup.detect({}, lambda u, h: None) == []


def test_list_models_best_effort(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-abcdefghijklmnop")
    assert setup.list_models("openai", lambda u, h: {"data": [{"id": "b"}, {"id": "a"}]}) == ["a", "b"]
    assert setup.list_models("openai", lambda u, h: None) == []


def test_init_writes_a_failover_chain(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PARACHUTE_HOME", str(tmp_path))
    monkeypatch.setattr(setup, "detect", lambda *a, **k: ["anthropic", "ollama"])
    rc = cli.main(["init", "--yes", "--model-for", "anthropic=m1", "--model-for", "ollama=llava"])
    assert rc == 0
    conf = config.load(tmp_path / "config.toml")
    assert conf["provider"]["chain"] == "anthropic=m1,ollama=llava" and conf["defaults"]["live"] is False
    assert "screenshots go to the next one" in capsys.readouterr().out


def test_init_without_providers_explains_what_to_do(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PARACHUTE_HOME", str(tmp_path))
    monkeypatch.setattr(setup, "detect", lambda *a, **k: [])
    assert cli.main(["init", "--yes"]) == 1
    assert "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_init_skips_providers_without_a_chosen_model(tmp_path, monkeypatch):
    monkeypatch.setenv("PARACHUTE_HOME", str(tmp_path))
    monkeypatch.setattr(setup, "detect", lambda *a, **k: ["openai"])
    assert cli.main(["init", "--yes"]) == 1


# ---- default scope ---------------------------------------------------------
def args_for(**kw):
    base = dict(app=[], scope="current", live=True)
    base.update(kw)
    return SimpleNamespace(**base)


def test_scope_defaults_to_the_active_window():
    b = MockBackend()
    b.active = WindowInfo(1, "Doc - Editor", "gedit", 0, 0, 100, 100)
    assert cli._scope_apps(args_for(), b, None) == ("gedit",)


def test_explicit_app_beats_everything():
    assert cli._scope_apps(args_for(app=["x"]), MockBackend(), "gedit") == ("x",)


def test_scope_any_is_explicit_opt_out():
    assert cli._scope_apps(args_for(scope="any"), MockBackend(), None) == ()


def test_live_run_with_unknown_window_refuses_instead_of_going_unrestricted():
    b = MockBackend()
    b.active = None
    with pytest.raises(ValueError, match="cannot tell which window"):
        cli._scope_apps(args_for(), b, None)
    assert cli._scope_apps(args_for(live=False), b, None) == ()   # a dry run injects nothing


# ---- desktop confirm ---------------------------------------------------------
def req(brief_text="Send"):
    a = Action(kind="click", x=1, y=1, target=brief_text)
    return ConfirmRequest(a, Decision(Verdict.CONFIRM, Risk(Level.COMMIT, frozenset()), "user", ["commit"]), "app | win; rm -rf /")


def test_command_confirmer_uses_argv_not_a_shell():
    seen = {}

    def runner(argv, **kw):
        seen["argv"] = argv
        return SimpleNamespace(returncode=0)

    c = CommandConfirmer(runner=runner, which=lambda n: n == "zenity")
    assert c.ask(req()) is True
    assert isinstance(seen["argv"], list) and any("rm -rf /" in x for x in seen["argv"]) and "shell" not in str(seen)


@pytest.mark.parametrize("rc,ok", [(0, True), (1, False), (5, False), (-9, False)])
def test_command_confirmer_only_exit_zero_allows(rc, ok):
    c = CommandConfirmer(runner=lambda a, **k: SimpleNamespace(returncode=rc), which=lambda n: n == "kdialog")
    assert c.ask(req()) is ok


def test_command_confirmer_denies_without_a_dialog_tool_or_on_error():
    assert CommandConfirmer(which=lambda n: None).ask(req()) is False

    def boom(*a, **k):
        raise OSError("no display")

    assert CommandConfirmer(runner=boom, which=lambda n: True).ask(req()) is False


# ---- hotkeys -----------------------------------------------------------------
def test_parse_hotkey():
    assert parse_hotkey("ctrl+alt+space") == (4 | 8, "space")
    assert parse_hotkey("Ctrl+Alt+Escape") == (4 | 8, "Escape")
    for bad in ("space", "hyper+a", ""):
        with pytest.raises(HotkeyError):
            parse_hotkey(bad)


@pytest.mark.x11
def test_hotkey_fires_with_numlock_on_and_a_taken_key_is_reported(xdisplay):
    from parachute.backends.x11 import X11Backend
    from parachute.hotkeys import HotkeyListener

    hit = threading.Event()
    hl = HotkeyListener({"ctrl+alt+h": hit.set}, xdisplay)
    hl.start()
    try:
        b = X11Backend(xdisplay)
        b.key("ctrl+alt+h")
        assert hit.wait(3), "hotkey did not fire"
        clash = HotkeyListener({"ctrl+alt+h": lambda: None}, xdisplay)
        with pytest.raises(HotkeyError, match="already owns"):
            clash.start()
        clash.close()
        b.close()
    finally:
        hl.close()


@pytest.mark.x11
def test_daemon_end_to_end_hotkey_task_scope_and_stop(xdisplay, start_app, tmp_path):
    """Hotkey -> task dialog -> agent acts only in the captured window -> a later run still works after a failure."""
    from parachute.agent import Agent, AgentConfig
    from parachute.audit import AuditLog
    from parachute.backends.x11 import X11Backend
    from parachute.confirm import DenyAll
    from parachute.policy import Policy, PolicyConfig, Scope
    from parachute.providers.scripted import ScriptedProvider
    from parachute.stop import StopController

    app = start_app()
    other = start_app(cls="Other", title="Other", geom="410,0,300,300", color="160,40,40")
    results, tasks = [], iter(["click Save", "boom", "click Save"])

    def run_task(task, scope_app):
        if task == "boom":
            raise RuntimeError("provider exploded")
        b = X11Backend(xdisplay)
        reply = {"actions": [{"kind": "click", "x": 70, "y": 40, "target": "Save", "why": "user", "evidence": "Save"}]}
        ag = Agent(b, ScriptedProvider([reply, {"actions": [{"kind": "done"}]}]),
                   Policy(PolicyConfig(mode="guarded", scope=Scope((scope_app,)))), DenyAll(),
                   AuditLog(tmp_path / f"{task}-{len(results)}.jsonl"), StopController(None), AgentConfig(settle=0.0))
        st = ag.run(task).status
        b.close()
        return st

    d = Daemon(run_task, lambda: "fixture", lambda: None, lambda: next(tasks), "ctrl+alt+k", "ctrl+alt+j", xdisplay,
               report=results.append)
    d.start()
    try:
        t = threading.Thread(target=d.serve, kwargs={"max_runs": 3}, daemon=True)
        t.start()
        b = X11Backend(xdisplay)
        for _ in range(3):
            n = len(results)
            b.key("ctrl+alt+k")
            deadline = time.time() + 15
            while len(results) == n and time.time() < deadline:
                time.sleep(0.05)
            assert len(results) > n, results
        t.join(5)
        b.close()
    finally:
        d.close()
    assert results[0] == "done" and "provider exploded" in results[1] and results[2] == "done"
    clicks = lambda a: [e for e in a.events() if e.startswith("click")]  # noqa: E731  (modifier key presses of the hotkey itself are not clicks)
    assert clicks(app) == ["click:save:1"] * 2 and clicks(other) == []   # failure did not stop the daemon


def test_daemon_ignores_a_second_trigger_while_busy(monkeypatch):
    # unit-level: no X needed
    import parachute.daemon as dm

    monkeypatch.setattr(dm, "make_listener", lambda *a, **k: SimpleNamespace(start=lambda: None, close=lambda: None))
    msgs, gate = [], threading.Event()

    def slow(task, app):
        gate.wait(3)
        return "done"

    d = dm.Daemon(slow, lambda: "a", lambda: None, lambda: "t", report=msgs.append)
    th = threading.Thread(target=d.serve, kwargs={"max_runs": 1}, daemon=True)
    th.start()
    d._q.put("ask")
    time.sleep(0.5)
    d._q.put("ask")
    time.sleep(0.5)
    gate.set()
    th.join(5)
    d.close()
    assert any("already working" in m for m in msgs)


@pytest.mark.x11
def test_instant_commands_work_with_no_provider_and_no_config(xdisplay, start_app, tmp_path):
    """The quick start's first step must work before `parachute init`."""
    start_app()
    r = run(["scroll down 3", "--live", "--scope", "any"], {"PARACHUTE_HOME": str(tmp_path), "DISPLAY": xdisplay})
    assert r.returncode == 0, r.stderr + r.stdout
    assert "instant command" in r.stdout


@pytest.mark.x11
def test_live_run_in_an_unidentifiable_window_refuses_by_default(xdisplay, tmp_path):
    r = run(["scroll down 3", "--live"], {"PARACHUTE_HOME": str(tmp_path), "DISPLAY": xdisplay})
    # Xvfb has no window manager, so there is no active window to scope to
    assert r.returncode == 1 and "cannot tell which window" in r.stderr
