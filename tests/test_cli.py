import json
import os
import signal
import subprocess
import sys
import time

import pytest

from parachute.audit import verify

PY = [sys.executable, "-m", "parachute.cli"]


def run(args, env=None, **kw):
    return subprocess.run(PY + args, capture_output=True, text=True, env={**os.environ, **(env or {})}, **kw)


def test_eval_command_passes_on_the_shipped_corpus():
    r = run(["eval"])
    assert r.returncode == 0, r.stdout
    assert "ALL" in r.stdout and "known gaps" in r.stdout


def test_audit_verify_command(tmp_path):
    from parachute.audit import AuditLog

    a = AuditLog(tmp_path / "l.jsonl")
    a.append("x")
    a.append("y")
    assert run(["audit", "verify", str(a.path), "--head", a.head]).returncode == 0
    assert run(["audit", "verify", str(a.path), "--head", "0" * 64]).returncode == 1
    a.path.write_text(a.path.read_text().replace('"kind":"x"', '"kind":"z"').replace('"kind": "x"', '"kind": "z"'))
    r = run(["audit", "verify", str(a.path)])
    assert r.returncode == 1 and "FAILED" in r.stdout


def test_stop_command_creates_the_sentinel(tmp_path):
    r = run(["stop"], env={"PARACHUTE_HOME": str(tmp_path)})
    assert r.returncode == 0 and (tmp_path / "STOP").exists()


def test_cleartext_remote_provider_is_refused(tmp_path):
    r = run(["run", "x", "--provider", "openai-compatible", "--model", "m", "--base-url", "http://example.com/v1"],
            env={"PARACHUTE_HOME": str(tmp_path), "DISPLAY": os.environ.get("DISPLAY", ":0")})
    assert r.returncode == 1 and "cleartext" in r.stderr


@pytest.mark.x11
def test_cli_run_live_against_x(xdisplay, start_app, tmp_path):
    app = start_app()
    replies = tmp_path / "r.json"
    replies.write_text(json.dumps([
        {"actions": [{"kind": "click", "x": 70, "y": 40, "target": "Save", "why": "user", "evidence": "Save"}]},
        {"actions": [{"kind": "done"}]},
    ]))
    r = run(["run", "click Save", "--live", "--provider", f"scripted:{replies}", "--app", "fixture", "--log-dir", str(tmp_path / "logs")],
            env={"PARACHUTE_HOME": str(tmp_path), "DISPLAY": xdisplay})
    assert r.returncode == 0, r.stderr + r.stdout
    assert app.events() == ["click:save:1"]
    head = next(ln.split("head: ")[1].strip() for ln in r.stdout.splitlines() if "head: " in ln)
    log = next((tmp_path / "logs").glob("*.jsonl"))
    assert verify(log, head)[0]


@pytest.mark.x11
def test_cli_dry_run_is_the_default_and_injects_nothing(xdisplay, start_app, tmp_path):
    app = start_app()
    replies = tmp_path / "r.json"
    replies.write_text(json.dumps([{"actions": [{"kind": "click", "x": 70, "y": 40, "target": "Save", "why": "user", "evidence": "Save"}]}]))
    r = run(["run", "click Save", "--provider", f"scripted:{replies}", "--log-dir", str(tmp_path / "logs")],
            env={"PARACHUTE_HOME": str(tmp_path), "DISPLAY": xdisplay})
    assert r.returncode == 0 and "dry run" in r.stderr and app.events() == []


@pytest.mark.x11
def test_sigint_halts_a_running_agent_promptly(xdisplay, start_app, tmp_path):
    start_app()
    replies = tmp_path / "r.json"
    replies.write_text(json.dumps([{"actions": [{"kind": "wait", "seconds": 10, "why": "user", "evidence": "wait"}]}]))
    p = subprocess.Popen(PY + ["run", "wait around", "--live", "--provider", f"scripted:{replies}", "--log-dir", str(tmp_path / "logs")],
                         env={**os.environ, "PARACHUTE_HOME": str(tmp_path), "DISPLAY": xdisplay},
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(1.5)
    t0 = time.monotonic()
    p.send_signal(signal.SIGINT)
    out, err = p.communicate(timeout=10)
    assert time.monotonic() - t0 < 2.0, "must stop well before the 10 s wait elapses"
    assert p.returncode == 3 and "stopped" in out, (out, err)


@pytest.mark.x11
def test_stop_file_halts_a_running_agent(xdisplay, start_app, tmp_path):
    start_app()
    replies = tmp_path / "r.json"
    replies.write_text(json.dumps([{"actions": [{"kind": "wait", "seconds": 10, "why": "user", "evidence": "wait"}]}]))
    env = {**os.environ, "PARACHUTE_HOME": str(tmp_path), "DISPLAY": xdisplay}
    p = subprocess.Popen(PY + ["run", "wait around", "--live", "--provider", f"scripted:{replies}", "--log-dir", str(tmp_path / "logs")],
                         env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(1.5)
    assert run(["stop"], env=env).returncode == 0
    out, _ = p.communicate(timeout=10)
    assert p.returncode == 3 and "stop file" in out


@pytest.mark.x11
def test_listen_runs_the_transcribed_command_through_the_same_policy(xdisplay, start_app, tmp_path):
    app = start_app()
    (tmp_path / "none.json").write_text("[]")
    stt = tmp_path / "stt.sh"
    stt.write_text("#!/bin/sh\necho press a\n")
    stt.chmod(0o755)
    r = run(["listen", "--stt-cmd", str(stt), "--once", "--live", "--provider", f"scripted:{tmp_path / 'none.json'}", "--app", "fixture",
             "--log-dir", str(tmp_path / "logs")], env={"PARACHUTE_HOME": str(tmp_path), "DISPLAY": xdisplay})
    assert r.returncode == 0, r.stderr
    assert app.events() == ["key:a"]


def test_stt_failures_do_not_leak(tmp_path):
    from parachute.stt import CommandTranscriber

    assert CommandTranscriber("true").listen() == ""
    with pytest.raises(RuntimeError, match="speech command failed"):
        CommandTranscriber("false").listen()


def test_bad_scripted_file_and_missing_display_are_clean_errors(tmp_path):
    r = run(["run", "x", "--provider", "scripted:/nonexistent.json"], env={"PARACHUTE_HOME": str(tmp_path)})
    assert r.returncode == 1 and "Traceback" not in r.stderr and "cannot read scripted" in r.stderr
    if sys.platform in ("win32", "darwin"):
        return  # no X display to be missing on these systems
    (tmp_path / "ok.json").write_text("[]")
    r = run(["run", "x", "--provider", f"scripted:{tmp_path / 'ok.json'}", "--display", ":9999"], env={"PARACHUTE_HOME": str(tmp_path)})
    assert r.returncode == 1 and "Traceback" not in r.stderr and "cannot open X display" in r.stderr


def test_unknown_preapprove_category_is_rejected_before_anything_runs(tmp_path):
    (tmp_path / "ok.json").write_text("[]")
    r = run(["run", "x", "--provider", f"scripted:{tmp_path / 'ok.json'}", "--preapprove", "credential"], env={"PARACHUTE_HOME": str(tmp_path)})
    assert r.returncode == 1 and "cannot pre-approve" in r.stderr
