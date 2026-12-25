"""Command line. Quickest start: `parachute init`, then `parachute "what you want done"`."""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from . import __version__
from . import config as cfgmod
from .agent import Agent, AgentConfig
from .audit import TEXT_MODES, AuditLog, verify
from .backends.base import BackendError
from .confirm import CommandConfirmer, TTYConfirmer
from .instant import parse_instant
from .policy import Policy, PolicyConfig, Scope
from .providers import ProviderError, make_provider
from .risk import PREAPPROVABLE
from .stop import StopController

COMMANDS = {"run", "listen", "daemon", "init", "recipe", "bench", "stop", "audit", "doctor", "eval"}
EXIT = {"done": 0, "dry-run": 0, "max_steps": 2, "stopped": 3, "denied": 4, "error": 1}


def home() -> Path:
    return Path(os.environ.get("PARACHUTE_HOME", Path.home() / ".parachute"))


def _add_run_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--live", action="store_true", default=None, help="actually inject input (default is a dry run)")
    p.add_argument("--strict", action="store_true", default=None, help="confirm every action, deny out-of-scope ones")
    p.add_argument("--provider", help="one provider, or a failover chain: anthropic=MODEL,openai=MODEL,ollama=MODEL")
    p.add_argument("--model", help="model name when --provider is a single name")
    p.add_argument("--base-url")
    p.add_argument("--key-env", help="NAME of the environment variable holding the API key")
    p.add_argument("--allow-insecure-http", action="store_true", help="allow cleartext http to a non-loopback host")
    p.add_argument("--app", action="append", help="application the run may act in (window class/title substring); repeatable")
    p.add_argument("--scope", choices=("current", "any"), help="current (default): only the window that is active at start; any: no limit")
    p.add_argument("--preapprove", help=f"comma list of categories to pre-approve: {','.join(sorted(PREAPPROVABLE))}")
    p.add_argument("--exclude", action="append", help="window class/title to black out of every frame (e.g. keepassxc); repeatable")
    p.add_argument("--max-steps", type=int, default=30)
    p.add_argument("--max-actions", type=int, default=200)
    p.add_argument("--max-seconds", type=float, default=600)
    p.add_argument("--max-side", type=int, help="downscale screenshots so the longest side is at most this (default 1024)")
    p.add_argument("--frame-format", choices=("jpeg", "png"), help="jpeg (default, much faster) or png (lossless)")
    p.add_argument("--settle", type=float, help="max seconds to wait for the screen to stop changing after acting (default 1.0)")
    p.add_argument("--log-dir")
    p.add_argument("--log-text", choices=TEXT_MODES, default="hash", help="how typed text appears in the audit log")
    p.add_argument("--keep-frames", action="store_true", help="save the masked frames sent to the model (0600)")
    p.add_argument("--display", help="X display, e.g. :0 (default $DISPLAY)")


def _resolve(args, conf: dict) -> None:
    """Fill every unset flag from the config file, then from built-in defaults. Flags always win."""
    g = lambda k, d=None: cfgmod.get(conf, "defaults", k, d)  # noqa: E731
    if args.provider is None:
        args.provider = cfgmod.get(conf, "provider", "chain") or "openai"
        args.base_url = args.base_url or cfgmod.get(conf, "provider", "base_url")
        args.key_env = args.key_env or cfgmod.get(conf, "provider", "key_env")
    args.live = bool(g("live", False)) if args.live is None else args.live
    args.strict = bool(g("strict", False)) if args.strict is None else args.strict
    args.app = args.app if args.app is not None else list(g("app", []))
    args.scope = args.scope or g("scope", "current")
    args.preapprove = args.preapprove if args.preapprove is not None else ",".join(g("preapprove", []))
    args.exclude = args.exclude if args.exclude is not None else list(g("exclude", []))
    args.max_side = args.max_side or g("max_side", 1024)
    args.frame_format = args.frame_format or g("frame_format", "jpeg")
    args.settle = args.settle if args.settle is not None else g("settle", 1.0)


def _scope_apps(args, backend, scope_app: str | None) -> tuple[str, ...]:
    """Which windows may this run act in?  Explicit --app > the window active when it started > refuse."""
    if args.app:
        return tuple(args.app)
    if args.scope == "any":
        return ()
    if scope_app:
        return (scope_app,)
    w = backend.active_window()
    if w and w.wm_class:
        return (w.wm_class,)
    if not args.live:
        return ()  # a dry run injects nothing, so being unable to scope it is harmless
    raise ValueError("cannot tell which window to limit this run to (no active window). "
                     "Pass --app NAME, or --scope any if you really want no limit.")


def _build(args, task: str = "", scope_app: str | None = None, confirmer=None) -> tuple[Agent, AuditLog, StopController]:
    from .backends import open_backend

    # Validate everything that does not need the screen first, so a typo in a
    # flag fails fast instead of after the display has been opened.
    # Model-free instant commands ("scroll down 3") need no provider, so they work before `init`.
    instant = parse_instant(task, (1000, 1000)) is not None
    provider = None if instant else make_provider(args.provider, args.model, args.base_url, args.key_env, args.allow_insecure_http)
    mode = "dry-run" if not args.live else ("strict" if args.strict else "guarded")
    pre = frozenset(x for x in args.preapprove.split(",") if x)
    backend = open_backend(args.display)
    try:
        apps = _scope_apps(args, backend, scope_app)
        cfg = PolicyConfig(mode=mode, preapprove=pre, scope=Scope(apps),
                           max_actions=args.max_actions, max_seconds=args.max_seconds)
    except Exception:
        backend.close()
        raise
    h = home()
    h.mkdir(parents=True, exist_ok=True, mode=0o700)
    log_dir = Path(args.log_dir) if args.log_dir else h / "runs"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    audit = AuditLog(log_dir / f"{stamp}-{os.getpid()}.jsonl", args.log_text)
    stop = StopController(h / "STOP")
    stop.clear_sentinel()
    stop.install_signals()
    if confirmer is None:
        confirmer = TTYConfirmer() if sys.stdin.isatty() else CommandConfirmer()
    acfg = AgentConfig(
        max_steps=args.max_steps, frame_max_side=args.max_side, frame_format=args.frame_format, settle=args.settle,
        exclude=tuple(args.exclude),
        keep_frames_dir=str(log_dir / f"{stamp}-{os.getpid()}-frames") if args.keep_frames else None,
    )
    if apps:
        print(f"[parachute] limited to: {', '.join(apps)}", file=sys.stderr)
    return Agent(backend, provider, Policy(cfg), confirmer, audit, stop, acfg), audit, stop


def expand_recipes(task: str, conf: dict) -> str:
    """``@name`` at the start of a task expands to the saved recipe text (plus anything typed after it)."""
    if task.startswith("@"):
        name, _, rest = task[1:].partition(" ")
        rec = conf.get("recipes", {})
        if name not in rec:
            raise ValueError(f"no recipe named {name!r}; saved: {', '.join(sorted(rec)) or 'none'}")
        return (rec[name] + " " + rest).strip()
    return task


def cmd_run(args) -> int:
    conf = cfgmod.load()
    _resolve(args, conf)
    task = expand_recipes(args.task, conf)
    agent, audit, _ = _build(args, task)
    if not args.live:
        print("[parachute] dry run: decisions are logged, nothing is executed. Add --live (or `parachute init --live`) to act.",
              file=sys.stderr)
    res = agent.run(task)
    print(f"[parachute] {res.status}: {res.reason}")
    print(f"[parachute] log: {audit.path}")
    print(f"[parachute] head: {res.head}")
    print("[parachute] keep the head hash: `parachute audit verify LOG --head HASH` also detects a truncated tail", file=sys.stderr)
    return EXIT.get(res.status, 1)


def cmd_listen(args) -> int:
    from .stt import make_transcriber

    conf = cfgmod.load()
    _resolve(args, conf)
    stt = make_transcriber(args.stt or args.stt_cmd or "local")
    rc, backoff = 0, 0.5
    while True:
        try:
            task = stt.listen()
        except Exception as e:  # a flaky microphone or STT command must not end a listening session
            print(f"[parachute] speech-to-text failed ({type(e).__name__}); retrying", file=sys.stderr)
            if args.once:
                return 1
            time.sleep(backoff)
            backoff = min(backoff * 2, 10)
            continue
        if not task:
            print("[parachute] heard nothing; exiting", file=sys.stderr)
            return rc
        backoff = 0.5
        print(f"[parachute] heard: {task!r}", file=sys.stderr)
        try:
            task = expand_recipes(task, conf)
            agent, audit, _ = _build(args, task)
            rc = EXIT.get(agent.run(task).status, 1)
        except (ProviderError, BackendError, ValueError, OSError) as e:
            print(f"parachute: {e}", file=sys.stderr)
            rc = 1
            if args.once:
                return rc
        if args.once:
            return rc


def cmd_daemon(args) -> int:
    from .daemon import Daemon, default_ask, notify
    from .hotkeys import HotkeyError

    conf = cfgmod.load()
    _resolve(args, conf)
    args.live = True if args.live is None else args.live
    ask_cmd = args.ask_cmd or cfgmod.get(conf, "daemon", "ask_cmd")
    ask_hk = args.ask_hotkey or cfgmod.get(conf, "daemon", "ask_hotkey", "ctrl+alt+space")
    stop_hk = args.stop_hotkey or cfgmod.get(conf, "daemon", "stop_hotkey", "ctrl+alt+Escape")
    make_provider(args.provider, args.model, args.base_url, args.key_env, args.allow_insecure_http)  # fail fast: a daemon without a provider is useless
    h = home()
    h.mkdir(parents=True, exist_ok=True, mode=0o700)

    def active_app() -> str | None:
        from .backends import open_backend

        b = open_backend(args.display)
        try:
            w = b.active_window()
            return w.wm_class if w and w.wm_class else None
        finally:
            b.close()

    def run_task(task: str, app: str | None) -> str:
        if not args.app and args.scope != "any" and not app:
            return "refused: could not tell which window you were in"
        task = expand_recipes(task, conf)
        agent, audit, _ = _build(args, task, scope_app=app, confirmer=CommandConfirmer())
        return agent.run(task).status

    if args.voice:
        from .daemon import voice_ask
        from .stt import make_transcriber

        ask = voice_ask(make_transcriber(args.voice, notify), notify)
    else:
        ask = default_ask(ask_cmd)
    d = Daemon(run_task, active_app, lambda: (h / "STOP").touch(), ask, ask_hk, stop_hk, args.display)
    try:
        d.start()
    except HotkeyError as e:
        print(f"parachute: {e}", file=sys.stderr)
        return 1
    notify(f"ready: {ask_hk} = new task, {stop_hk} = stop" + ("" if args.live else " (dry run: add --live to act)"))
    try:
        d.serve()
    except KeyboardInterrupt:
        pass
    finally:
        d.close()
    return 0


def cmd_init(args) -> int:
    from . import setup

    found = setup.detect()
    given = dict(x.split("=", 1) for x in args.model_for or [] if "=" in x)
    print("Looking for model providers on this machine...", file=sys.stderr)
    if not found:
        print("parachute: none found. Set ANTHROPIC_API_KEY / OPENAI_API_KEY / OPENROUTER_API_KEY, or start Ollama, then rerun.",
              file=sys.stderr)
        return 1
    chain = []
    for name in found:
        model = given.get(name)
        if not model and not args.yes:
            models = setup.list_models(name)
            shown = ", ".join(models[:12]) + (" ..." if len(models) > 12 else "")
            ans = input(f"{name}: model to use (needs vision){' [' + shown + ']' if shown else ''}; Enter to skip: ").strip()
            model = ans or None
        if model:
            chain.append(f"{name}={model}")
        elif args.yes:
            print(f"  skipping {name}: pass --model-for {name}=MODEL to include it", file=sys.stderr)
    if not chain:
        print("parachute: no provider/model chosen; pass --model-for NAME=MODEL", file=sys.stderr)
        return 1
    live = args.live
    if live is None and not args.yes:
        live = input("Act for real by default? Every risky action still asks first. [y/N]: ").strip().lower() in ("y", "yes")
    conf = cfgmod.load()
    conf["provider"] = {"chain": ",".join(chain)}
    conf.setdefault("defaults", {}).update({"live": bool(live), "scope": "current"})
    conf.setdefault("daemon", {}).setdefault("ask_hotkey", "ctrl+alt+space")
    conf["daemon"].setdefault("stop_hotkey", "ctrl+alt+Escape")
    out = cfgmod.save(conf)
    print(f"wrote {out}")
    print(f"providers (in failover order): {', '.join(chain)}")
    if len(chain) > 1:
        print("note: if the first provider is down, your screenshots go to the next one in this list.")
    print('try:  parachute "scroll down 3"        (works with no model at all)')
    print('then: parachute "your task"            |   parachute daemon   (hotkey mode)')
    return 0


def cmd_recipe(args) -> int:
    conf = cfgmod.load()
    rec = conf.setdefault("recipes", {})
    if args.recipe_cmd == "add":
        if not args.name.replace("-", "").replace("_", "").isalnum():
            raise ValueError("recipe names may contain letters, digits, - and _")
        rec[args.name] = args.text
        cfgmod.save(conf)
        print(f"saved @{args.name}")
    elif args.recipe_cmd == "rm":
        if rec.pop(args.name, None) is None:
            raise ValueError(f"no recipe named {args.name!r}")
        cfgmod.save(conf)
        print(f"removed @{args.name}")
    else:
        for k, v in sorted(rec.items()):
            print(f"@{k}: {v}")
    return 0


def cmd_bench(args) -> int:
    from .backends import open_backend, platform_name
    from .backends.mock import MockBackend
    from .bench import run_bench

    if args.display or os.environ.get("DISPLAY") or platform_name() != "x11":
        b = open_backend(args.display)
        print(f"backend: real {platform_name()} screen (capture and encode are real)")
    else:
        b = MockBackend()
        print("backend: mock (no display); capture cost is not representative")
    print(run_bench(b, args.ttft_ms, args.gen_ms, args.actions, args.runs, args.frame_format, args.exec_ms))
    return 0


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
    label = "backend"
    rows.append(("python", sys.version.split()[0], True))
    try:
        from .backends import open_backend, platform_name

        label = {"x11": "X11 + XTEST", "windows": "Windows (user32)", "macos": "macOS (Quartz)"}[platform_name()]
        b = open_backend(args.display)
        rows.append((label, f"{b.screen_size()[0]}x{b.screen_size()[1]}", True))
        w = b.active_window()
        rows.append(("active window", w.label() if w else "none (no window manager?)", w is not None))
        b.close()
    except Exception as e:
        rows.append((label, str(e), False))
    if sys.platform not in ("win32", "darwin") and os.environ.get("XDG_SESSION_TYPE") == "wayland":
        rows.append(("session", "Wayland: synthetic input is blocked by design; use an X11 session", False))
    for name, val, ok in rows:
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {val}")
    return 0 if all(ok for *_, ok in rows) else 1


def cmd_eval(args) -> int:
    from .evals.run import run

    return run(args.corpus)


def _harden_streams(*streams) -> None:
    """A window title with an emoji or a zero-width space must not crash printing on a legacy Windows console."""
    for s in streams or (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _harden_streams()
    ap = argparse.ArgumentParser(prog="parachute", description=__doc__)
    ap.add_argument("--version", action="version", version=f"parachute {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    r = sub.add_parser("run", help="run one task")
    r.add_argument("task")
    _add_run_flags(r)
    r.set_defaults(fn=cmd_run)

    dm = sub.add_parser("daemon", help="always-on: global hotkey asks for a task, another stops it")
    dm.add_argument("--ask-hotkey")
    dm.add_argument("--stop-hotkey")
    dm.add_argument("--ask-cmd", help="command that prints the task on stdout (default: the system input dialog)")
    dm.add_argument("--voice", nargs="?", const="local", metavar="SPEC",
                    help="speak the task instead of typing it: local, local:MODEL, or a command that prints the transcript")
    _add_run_flags(dm)
    dm.set_defaults(fn=cmd_daemon)

    ini = sub.add_parser("init", help="detect providers and write ~/.parachute/config.toml")
    ini.add_argument("--model-for", action="append", metavar="NAME=MODEL", help="model to use with a provider; repeatable")
    ini.add_argument("--yes", action="store_true", help="no questions; only providers given with --model-for")
    ini.add_argument("--live", action="store_true", default=None, help="make acting for real the default")
    ini.set_defaults(fn=cmd_init)

    rc = sub.add_parser("recipe", help="save tasks you repeat: `recipe add NAME TEXT`, then `parachute @NAME`")
    rsub = rc.add_subparsers(dest="recipe_cmd", required=True)
    ra = rsub.add_parser("add")
    ra.add_argument("name")
    ra.add_argument("text")
    rr = rsub.add_parser("rm")
    rr.add_argument("name")
    rsub.add_parser("list")
    rc.set_defaults(fn=cmd_recipe)

    bn = sub.add_parser("bench", help="where a step's time goes, with a simulated model")
    bn.add_argument("--display")
    bn.add_argument("--ttft-ms", type=int, default=800)
    bn.add_argument("--gen-ms", type=int, default=400)
    bn.add_argument("--exec-ms", type=int, default=250, help="simulated time to perform one action")
    bn.add_argument("--actions", type=int, default=4)
    bn.add_argument("--runs", type=int, default=5)
    bn.add_argument("--frame-format", choices=("jpeg", "png"), default="jpeg")
    bn.set_defaults(fn=cmd_bench)

    li = sub.add_parser("listen", help="voice loop: listen, transcribe, run the task. Default is on-device speech (--stt local)")
    li.add_argument("--stt", help="local, local:MODEL (faster-whisper model name), or a command that prints the transcript")
    li.add_argument("--stt-cmd", help="same as --stt with a command")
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

    argv = list(sys.argv[1:] if argv is None else argv)
    # `parachute "do something"` is shorthand for `parachute run "do something"`
    if argv and not argv[0].startswith("-") and argv[0] not in COMMANDS:
        argv = ["run", *argv]
    args = ap.parse_args(argv)
    try:
        return args.fn(args)
    except (ProviderError, BackendError, ValueError, OSError) as ex:
        print(f"parachute: {ex}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
