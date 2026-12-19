"""Command line: parachute run | listen | stop | audit verify | doctor | eval."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import __version__
from .agent import Agent, AgentConfig
from .audit import TEXT_MODES, AuditLog, verify
from .backends.base import BackendError
from .confirm import DenyAll, TTYConfirmer
from .policy import Policy, PolicyConfig, Scope
from .providers import ProviderError, make_provider
from .risk import PREAPPROVABLE
from .stop import StopController

EXIT = {"done": 0, "dry-run": 0, "max_steps": 2, "stopped": 3, "denied": 4, "error": 1}


def home() -> Path:
    return Path(os.environ.get("PARACHUTE_HOME", Path.home() / ".parachute"))


def _add_run_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--live", action="store_true", help="actually inject input (default is a dry run)")
    p.add_argument("--strict", action="store_true", help="confirm every action, deny out-of-scope ones")
    p.add_argument("--provider", default="openai", help="openai | anthropic | openrouter | ollama | lmstudio | openai-compatible | scripted:FILE")
    p.add_argument("--model", help="model name (required for real providers; none is hard-coded)")
    p.add_argument("--base-url")
    p.add_argument("--key-env", help="NAME of the environment variable holding the API key")
    p.add_argument("--allow-insecure-http", action="store_true", help="allow cleartext http to a non-loopback host")
    p.add_argument("--app", action="append", default=[], help="application the run may act in (window class/title substring); repeatable")
    p.add_argument("--preapprove", default="", help=f"comma list of categories to pre-approve: {','.join(sorted(PREAPPROVABLE))}")
    p.add_argument("--exclude", action="append", default=[], help="window class/title to black out of every frame (e.g. keepassxc); repeatable")
    p.add_argument("--max-steps", type=int, default=30)
    p.add_argument("--max-actions", type=int, default=200)
    p.add_argument("--max-seconds", type=float, default=600)
    p.add_argument("--max-side", type=int, default=1280, help="downscale screenshots so the longest side is at most this")
    p.add_argument("--log-dir")
    p.add_argument("--log-text", choices=TEXT_MODES, default="hash", help="how typed text appears in the audit log")
    p.add_argument("--keep-frames", action="store_true", help="save the masked frames sent to the model (0600)")
    p.add_argument("--display", help="X display, e.g. :0 (default $DISPLAY)")


def _build(args) -> tuple[Agent, AuditLog, StopController]:
    from .backends.x11 import X11Backend

    # Validate everything that does not need the screen first, so a typo in a
    # flag fails fast instead of after the display has been opened.
    provider = make_provider(args.provider, args.model, args.base_url, args.key_env, args.allow_insecure_http)
    mode = "dry-run" if not args.live else ("strict" if args.strict else "guarded")
    pre = frozenset(x for x in args.preapprove.split(",") if x)
    cfg = PolicyConfig(
        mode=mode, preapprove=pre, scope=Scope(tuple(args.app)),
        max_actions=args.max_actions, max_seconds=args.max_seconds,
    )
    backend = X11Backend(args.display)
    h = home()
    h.mkdir(parents=True, exist_ok=True, mode=0o700)
    log_dir = Path(args.log_dir) if args.log_dir else h / "runs"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    audit = AuditLog(log_dir / f"{stamp}-{os.getpid()}.jsonl", args.log_text)
    stop = StopController(h / "STOP")
    stop.clear_sentinel()
    stop.install_signals()
    confirmer = TTYConfirmer() if sys.stdin.isatty() else DenyAll()
    acfg = AgentConfig(
        max_steps=args.max_steps, frame_max_side=args.max_side, exclude=tuple(args.exclude),
        keep_frames_dir=str(log_dir / f"{stamp}-{os.getpid()}-frames") if args.keep_frames else None,
    )
    return Agent(backend, provider, Policy(cfg), confirmer, audit, stop, acfg), audit, stop


def cmd_run(args) -> int:
    agent, audit, _ = _build(args)
    if not args.live:
        print("[parachute] dry run: decisions are logged, nothing is executed. Add --live to act.", file=sys.stderr)
    res = agent.run(args.task)
    print(f"[parachute] {res.status}: {res.reason}")
    print(f"[parachute] log: {audit.path}")
    print(f"[parachute] head: {res.head}")
    print("[parachute] keep the head hash: `parachute audit verify LOG --head HASH` also detects a truncated tail", file=sys.stderr)
    return EXIT.get(res.status, 1)


def cmd_listen(args) -> int:
    from .stt import CommandTranscriber

    stt = CommandTranscriber(args.stt_cmd)
    rc = 0
    while True:
        task = stt.listen()
        if not task:
            print("[parachute] heard nothing; exiting", file=sys.stderr)
            return rc
        print(f"[parachute] heard: {task!r}", file=sys.stderr)
        agent, audit, _ = _build(args)
        rc = EXIT.get(agent.run(task).status, 1)
        if args.once:
            return rc


def cmd_stop(_args) -> int:
    h = home()
    h.mkdir(parents=True, exist_ok=True, mode=0o700)
    (h / "STOP").touch()
    print("stop requested: any running parachute will halt before its next input event")
    return 0


def cmd_audit_verify(args) -> int:
    ok, n, msg = verify(args.file, args.head)
    print(f"{'OK' if ok else 'FAILED'}: {n} records; {msg}")
    return 0 if ok else 1


def cmd_doctor(args) -> int:
    rows = []
    rows.append(("python", sys.version.split()[0], True))
    try:
        from .backends.x11 import X11Backend

        b = X11Backend(args.display)
        rows.append(("X11 + XTEST", f"{b.screen_size()[0]}x{b.screen_size()[1]}", True))
        w = b.active_window()
        rows.append(("active window", w.label() if w else "none (no window manager?)", w is not None))
        b.close()
    except Exception as e:
        rows.append(("X11 + XTEST", str(e), False))
    if os.environ.get("XDG_SESSION_TYPE") == "wayland":
        rows.append(("session", "Wayland: synthetic input is blocked by design; use an X11 session", False))
    for name, val, ok in rows:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {val}")
    return 0 if all(ok for *_, ok in rows) else 1


def cmd_eval(args) -> int:
    from .evals.run import run

    return run(args.corpus)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="parachute", description=__doc__)
    ap.add_argument("--version", action="version", version=f"parachute {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="run one task")
    r.add_argument("task")
    _add_run_flags(r)
    r.set_defaults(fn=cmd_run)

    li = sub.add_parser("listen", help="push-to-talk loop: run --stt-cmd, treat its first stdout line as the task")
    li.add_argument("--stt-cmd", required=True)
    li.add_argument("--once", action="store_true")
    _add_run_flags(li)
    li.set_defaults(fn=cmd_listen)

    s = sub.add_parser("stop", help="halt any running agent (bind this to a global hotkey)")
    s.set_defaults(fn=cmd_stop)

    a = sub.add_parser("audit", help="audit log tools")
    asub = a.add_subparsers(dest="audit_cmd", required=True)
    v = asub.add_parser("verify", help="verify a log's hash chain")
    v.add_argument("file")
    v.add_argument("--head", help="head hash printed at the end of the run, to detect tail truncation")
    v.set_defaults(fn=cmd_audit_verify)

    d = sub.add_parser("doctor", help="check this machine can run Parachute")
    d.add_argument("--display")
    d.set_defaults(fn=cmd_doctor)

    e = sub.add_parser("eval", help="run the policy red-team corpus")
    e.add_argument("--corpus")
    e.set_defaults(fn=cmd_eval)

    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (ProviderError, BackendError, ValueError, OSError) as ex:
        print(f"parachute: {ex}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
