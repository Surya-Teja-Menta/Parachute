"""The agent loop: observe -> propose -> decide -> (confirm) -> act -> record."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import __version__
from .actions import Action, ActionError, parse_reply, rescale
from .audit import AuditLog, text_view
from .backends.base import Backend, BackendError, WindowInfo
from .confirm import Confirmer, ConfirmRequest
from .frame import Frame, crop_around, encode, mask
from .instant import parse_instant
from .policy import Decision, Policy, Verdict
from .prompt import SYSTEM_PROMPT, user_turn
from .providers.base import Provider, ProviderError
from .redact import redact
from .stop import StopController

POINTER = ("move", "click", "double_click", "right_click", "drag", "scroll")


@dataclass
class AgentConfig:
    max_steps: int = 30
    settle: float = 0.2
    frame_max_side: int = 1280
    exclude: tuple[str, ...] = ()  # window classes/titles blacked out of every frame
    max_parse_failures: int = 3
    type_chunk: int = 2
    keep_frames_dir: str | None = None


@dataclass
class RunResult:
    status: str  # done | dry-run | stopped | denied | max_steps | error
    steps: int = 0
    actions_run: int = 0
    reason: str = ""
    head: str = ""


class _Halt(Exception):
    def __init__(self, status: str, reason: str) -> None:
        self.status, self.reason = status, reason


def action_log(a: Action, mode: str) -> dict:
    d: dict = {"kind": a.kind, "origin": a.origin}
    for f in ("x", "y", "x2", "y2"):
        if getattr(a, f) is not None:
            d[f] = getattr(a, f)
    if a.target:
        d["target"] = a.target[:80]
    if a.keys:
        d["keys"] = a.keys
    if a.amount:
        d["amount"] = a.amount
    if a.text:
        d["text"] = text_view(a.text, mode)
    if a.evidence:
        d["evidence"] = text_view(a.evidence, mode)
    return d


class Agent:
    def __init__(
        self,
        backend: Backend,
        provider: Provider | None,
        policy: Policy,
        confirmer: Confirmer,
        audit: AuditLog,
        stop: StopController,
        cfg: AgentConfig | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.b, self.provider, self.policy = backend, provider, policy
        self.confirmer, self.audit, self.stop = confirmer, audit, stop
        self.cfg = cfg or AgentConfig()
        self._sleep = sleep
        probe = getattr(backend, "takeover_probe", None)
        if callable(probe) and policy.cfg.mode != "dry-run":
            stop.add_probe(probe)
        self._actions_run = 0
        self._img = None

    # ------------------------------------------------------------------ run
    def run(self, task: str) -> RunResult:
        a = self.audit
        cfg = self.policy.cfg
        a.append(
            "session_start", version=__version__, mode=cfg.mode, scope=list(cfg.scope.apps),
            preapprove=sorted(cfg.preapprove), exclude=list(self.cfg.exclude),
            task=text_view(task, a.text_mode),
        )
        steps = 0
        try:
            size = self.b.screen_size()
            instant = parse_instant(task, size)
            if instant is not None:
                steps = 1
                fb: list[str] = []
                self._batch(instant, task, fb)
                if fb:
                    raise _Halt("denied", fb[0])
                raise _Halt("dry-run" if cfg.mode == "dry-run" else "done", "instant command")

            if self.provider is None:
                raise _Halt("error", "no provider configured")
            feedback: list[str] = []
            history: list[str] = []
            parse_fail = 0
            for steps in range(1, self.cfg.max_steps + 1):
                if self.stop.check():
                    raise _Halt("stopped", self.stop.reason)
                frame, win = self._observe()
                text = user_turn(task, (frame.width, frame.height), win.label() if win else "(unknown)", feedback, history)
                feedback = []
                try:
                    raw = self.provider.decide(SYSTEM_PROMPT, text, frame.png)
                except ProviderError as e:
                    raise _Halt("error", redact(str(e))) from None
                if self.stop.check():  # the model may have taken seconds to answer
                    raise _Halt("stopped", self.stop.reason)
                try:
                    reply = parse_reply(raw, (frame.width, frame.height))
                except ActionError as e:
                    parse_fail += 1
                    a.append("bad_reply", error=str(e)[:200])
                    if parse_fail >= self.cfg.max_parse_failures:
                        raise _Halt("error", f"model produced {parse_fail} invalid replies in a row") from None
                    feedback.append(f"Your last reply was invalid ({e}). Reply with one valid JSON object.")
                    continue
                parse_fail = 0
                a.append("model_reply", step=steps, say=text_view(reply.say, a.text_mode),
                         actions=[action_log(x, a.text_mode) for x in reply.actions])
                real = [rescale(x, 1 / frame.scale) for x in reply.actions]
                real = [self._clamp(x, size) for x in real]
                history.extend(x.brief() for x in real)
                finished = self._batch(real, task, feedback)
                if finished:
                    raise _Halt("done", reply.say or "model reported the task complete")
                if cfg.mode == "dry-run":
                    raise _Halt("dry-run", "dry run: first step evaluated, nothing executed")
                self._sleep(self.cfg.settle)
            raise _Halt("max_steps", f"stopped after {self.cfg.max_steps} steps")
        except _Halt as h:
            status, reason = h.status, h.reason
        except BackendError as e:
            status, reason = "error", f"backend: {e}"
        finally:
            try:
                self.b.release_all()
            except Exception:
                pass
        a.append("session_end", status=status, reason=reason[:200], steps=steps, actions_run=self._actions_run)
        return RunResult(status, steps, self._actions_run, reason, a.head)

    # ------------------------------------------------------------- internals
    def _clamp(self, a: Action, size: tuple[int, int]) -> Action:
        from dataclasses import replace

        def c(v, hi):
            return None if v is None else max(0, min(v, hi - 1))

        return replace(a, x=c(a.x, size[0]), y=c(a.y, size[1]), x2=c(a.x2, size[0]), y2=c(a.y2, size[1]))

    def _observe(self) -> tuple[Frame, WindowInfo | None]:
        img = self.b.screenshot()
        wins = self.b.windows() if self.cfg.exclude else []
        masked_img, n = mask(img, wins, self.cfg.exclude)
        self._img = masked_img  # the human sees the same masked view the model does
        frame = encode(masked_img, self.cfg.frame_max_side, n)
        self.audit.append("frame", sha256=frame.sha256[:16], size=[frame.width, frame.height], scale=round(frame.scale, 4), masked=n)
        if self.cfg.keep_frames_dir:
            d = Path(self.cfg.keep_frames_dir)
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            p = d / f"{self.audit._seq:05d}.png"
            p.write_bytes(frame.png)
            p.chmod(0o600)
        return frame, self.b.active_window()

    def _batch(self, actions: list[Action], task: str, feedback: list[str]) -> bool:
        """Run a batch. Returns True when the model signalled completion."""
        for i, act in enumerate(actions):
            if self.stop.check():
                raise _Halt("stopped", self.stop.reason)
            if act.kind == "done":
                self.audit.append("decision", action=action_log(act, self.audit.text_mode), verdict="allow", reasons=["done"])
                return True
            win = self._target_window(act)
            d = self.policy.decide(act, win, task)
            self.audit.append(
                "decision", action=action_log(act, self.audit.text_mode), verdict=d.verdict.value,
                level=d.risk.level.name, tags=sorted(d.risk.tags), origin=d.origin, reasons=list(d.reasons),
                window=win.label()[:120] if win else None,
            )
            skipped = len(actions) - i - 1
            tail = f" ({skipped} later action(s) skipped)" if skipped else ""
            if d.stop_run:
                raise _Halt("denied", "; ".join(d.reasons))
            if d.verdict is Verdict.DENY:
                feedback.append(f"REFUSED {act.brief()}: {'; '.join(d.reasons)}{tail}")
                return False
            if self.policy.cfg.mode == "dry-run":
                continue
            if d.verdict is Verdict.CONFIRM and not self._confirmed(act, d, win):
                feedback.append(f"DECLINED by user: {act.brief()}{tail}")
                return False
            self._perform(act)
            self._actions_run += 1
        return False

    def _target_window(self, a: Action) -> WindowInfo | None:
        """The window this action will land in: under the pointer for pointer actions,
        the keyboard-focus window for keys and typing."""
        if a.kind in POINTER and a.x is not None and a.y is not None:
            return self.b.window_at(a.x, a.y)
        return self.b.active_window()

    def _confirmed(self, act: Action, d: Decision, win: WindowInfo | None) -> bool:
        crop = None
        if act.kind in POINTER and self._img is not None and act.x is not None and act.y is not None:
            crop = crop_around(self._img, act.x, act.y)
        ok = self.confirmer.ask(ConfirmRequest(act, d, win.label() if win else "(unknown)", crop))
        self.audit.append("confirm", action=act.brief(), approved=bool(ok))
        if not ok:
            return False
        # The world may have changed while the human was reading the prompt.
        now = self._target_window(act)
        same = (now.wid, now.title) == (win.wid, win.title) if (now and win) else (now is None and win is None)
        if not same:
            self.audit.append("confirm_void", reason="active window changed during approval")
            return False
        return not self.stop.check()

    def _perform(self, a: Action) -> None:
        b, chk = self.b, self.stop.check
        try:
            if a.kind == "move":
                b.move(a.x, a.y)
            elif a.kind == "click":
                b.click(a.x, a.y, 1, 1)
            elif a.kind == "double_click":
                b.click(a.x, a.y, 1, 2)
            elif a.kind == "right_click":
                b.click(a.x, a.y, 3, 1)
            elif a.kind == "drag":
                b.drag(a.x, a.y, a.x2, a.y2)
            elif a.kind == "scroll":
                b.scroll(a.x, a.y, a.amount)
            elif a.kind == "type":
                typed = b.type_text(a.text, chk, self.cfg.type_chunk)
                if typed < len(a.text):
                    self.audit.append("exec", action=a.brief(), partial=typed)
                    raise _Halt("stopped", self.stop.reason or "stopped while typing")
            elif a.kind == "key":
                b.key(a.keys)
            elif a.kind == "wait":
                end = time.monotonic() + a.seconds
                while time.monotonic() < end:
                    if chk():
                        raise _Halt("stopped", self.stop.reason)
                    self._sleep(min(0.1, max(0.0, end - time.monotonic())))
            self.audit.append("exec", action=a.brief(), ok=True)
        except BackendError as e:
            self.audit.append("exec", action=a.brief(), ok=False, error=str(e)[:200])
            raise
