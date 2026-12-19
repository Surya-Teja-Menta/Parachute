"""The agent loop: observe -> propose (streaming) -> decide -> (confirm) -> act -> record.

Latency design: the model's reply is consumed as a stream. Each action is
validated, policied and executed the moment its closing brace arrives, while the
model is still writing the next one. The policy sees every action individually,
so streaming changes *when* an action runs, never *whether* it is allowed.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import __version__
from .actions import MAX_BATCH, Action, ActionError, extract_json, parse_action, parse_reply, rescale
from .actionstream import ActionStream
from .audit import AuditLog, text_view
from .backends.base import Backend, BackendError, WindowInfo
from .confirm import Confirmer, ConfirmRequest
from .frame import Frame, crop_around, encode, mask
from .instant import parse_instant
from .policy import Decision, Policy, Verdict
from .prompt import SYSTEM_PROMPT, user_turn
from .providers.base import Provider, ProviderError
from .redact import redact
from .settle import wait_stable
from .stop import StopController

POINTER = ("move", "click", "double_click", "right_click", "drag", "scroll")


@dataclass
class AgentConfig:
    max_steps: int = 30
    settle: float = 1.0  # max seconds to wait for the screen to stop changing after acting (0 = don't wait)
    settle_interval: float = 0.05
    frame_max_side: int = 1024
    frame_format: str = "jpeg"
    frame_quality: int = 80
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


def _ms(a: float, b: float) -> int:
    return round((b - a) * 1000)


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
        self._img = None  # last masked frame, for confirmation crops
        self._carry = None  # full-size capture left over from the settle wait

    # ------------------------------------------------------------------ run
    def run(self, task: str) -> RunResult:
        a = self.audit
        cfg = self.policy.cfg
        a.append(
            "session_start", version=__version__, mode=cfg.mode, scope=list(cfg.scope.apps),
            preapprove=sorted(cfg.preapprove), exclude=list(self.cfg.exclude),
            provider=getattr(self.provider, "name", None), task=text_view(task, a.text_mode),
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
                ran_before = self._actions_run
                t0 = time.monotonic()
                frame, win, cap_ms, enc_ms = self._observe()
                text = user_turn(task, (frame.width, frame.height), win.label() if win else "(unknown)", feedback, history)
                feedback = []
                finished, bad = self._model_step(task, text, frame, size, feedback, history, steps, (t0, cap_ms, enc_ms))
                if bad:
                    parse_fail += 1
                    a.append("bad_reply", error=bad[:200])
                    if parse_fail >= self.cfg.max_parse_failures:
                        raise _Halt("error", f"model produced {parse_fail} invalid replies in a row")
                    feedback.append(f"Your last reply was invalid ({bad}). Reply with one valid JSON object.")
                    continue
                parse_fail = 0
                if finished:
                    raise _Halt("done", "model reported the task complete")
                if cfg.mode == "dry-run":
                    raise _Halt("dry-run", "dry run: first step evaluated, nothing executed")
                if self.cfg.settle > 0 and self._actions_run > ran_before:
                    img, waited, settled = wait_stable(
                        self.b, self.cfg.settle, self.cfg.settle_interval, self.stop.check, self._sleep
                    )
                    self._carry = img
                    a.append("settle", ms=round(waited * 1000), settled=settled)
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

    # ------------------------------------------------------------- model step
    def _model_step(self, task, text, frame, size, feedback, history, step, t_obs) -> tuple[bool, str]:
        """Stream one model reply, acting on each action as it completes.

        Returns (finished, bad_reply_error). ``bad_reply_error`` is non-empty only when
        the reply contained no usable action at all.
        """
        prov = self.provider
        t0, cap_ms, enc_ms = t_obs
        t_req = time.monotonic()
        stream_fn = getattr(prov, "stream", None)
        try:
            chunks = (
                stream_fn(SYSTEM_PROMPT, text, frame.png, frame.media_type)
                if stream_fn else iter([prov.decide(SYSTEM_PROMPT, text, frame.png, frame.media_type)])
            )
        except ProviderError as e:
            raise _Halt("error", redact(str(e))) from None
        astream, full = ActionStream(), []
        n = 0
        t_first = t_act = None
        finished = blocked = False
        w, h = frame.width, frame.height
        try:
            for chunk in chunks:
                if t_first is None:
                    t_first = time.monotonic()
                full.append(chunk)
                if self.stop.check():  # the model may take seconds; the human may have hit stop
                    raise _Halt("stopped", self.stop.reason)
                for d in astream.feed(chunk):
                    n += 1
                    if n > MAX_BATCH:
                        feedback.append(f"At most {MAX_BATCH} actions per reply; the rest were ignored.")
                        blocked = True
                        break
                    try:
                        act = parse_action(d, (w, h))
                    except ActionError as e:
                        self.audit.append("bad_action", error=str(e)[:200])
                        feedback.append(f"Invalid action ({e}); the rest of that reply was skipped.")
                        blocked = True
                        break
                    act = self._clamp(rescale(act, 1 / frame.scale), size)
                    if t_act is None:
                        t_act = time.monotonic()
                    history.append(act.brief())
                    self.audit.append("model_action", step=step, action=action_log(act, self.audit.text_mode))
                    res = self._run_one(act, task, feedback)
                    if res == "done":
                        finished = True
                        break
                    if res == "blocked":
                        blocked = True
                        break
                if finished or blocked or astream.error:
                    break
        except ProviderError as e:
            if n == 0:
                raise _Halt("error", redact(str(e))) from None
            # actions already ran; keep going. The next step re-observes and the failover skips this provider.
            feedback.append("Your previous reply was cut off; look at the screen again.")
        finally:
            close = getattr(chunks, "close", None)
            if callable(close):
                close()
        t_end = time.monotonic()
        exec_note = {}
        if getattr(prov, "last_used", None):
            exec_note["provider"] = prov.last_used
        self.audit.append(
            "step_timing", step=step, capture_ms=cap_ms, encode_ms=enc_ms,
            model_first_chunk_ms=None if t_first is None else _ms(t_req, t_first),
            model_first_action_ms=None if t_act is None else _ms(t_req, t_act),
            step_total_ms=_ms(t0, t_end), actions=n, **exec_note,
        )
        if finished:
            return True, ""
        if blocked:
            return False, ""
        if n == 0:
            try:
                reply = parse_reply("".join(full), (w, h))
            except ActionError as e:
                return False, str(e)
            if reply.done:
                return True, ""
            feedback.append("Your reply had no actions. Return an action, or done when the task is complete.")
            return False, ""
        try:  # actions all ran; honour a trailing "done": true
            obj = extract_json("".join(full))
            if isinstance(obj, dict) and obj.get("done") is True:
                return True, ""
        except ActionError:
            pass
        return False, ""

    # ------------------------------------------------------------- internals
    def _clamp(self, a: Action, size: tuple[int, int]) -> Action:
        def c(v, hi):
            return None if v is None else max(0, min(v, hi - 1))

        return replace(a, x=c(a.x, size[0]), y=c(a.y, size[1]), x2=c(a.x2, size[0]), y2=c(a.y2, size[1]))

    def _observe(self) -> tuple[Frame, WindowInfo | None, int, int]:
        t0 = time.monotonic()
        img, self._carry = (self._carry or self.b.screenshot()), None
        wins = self.b.windows() if self.cfg.exclude else []
        masked_img, n = mask(img, wins, self.cfg.exclude)
        t1 = time.monotonic()
        self._img = masked_img  # the human sees the same masked view the model does
        frame = encode(masked_img, self.cfg.frame_max_side, n, self.cfg.frame_format, self.cfg.frame_quality)
        t2 = time.monotonic()
        self.audit.append("frame", sha256=frame.sha256[:16], size=[frame.width, frame.height],
                          scale=round(frame.scale, 4), masked=n, bytes=len(frame.png), fmt=frame.media_type)
        if self.cfg.keep_frames_dir:
            d = Path(self.cfg.keep_frames_dir)
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
            ext = "jpg" if frame.media_type == "image/jpeg" else "png"
            p = d / f"{self.audit._seq:05d}.{ext}"
            p.write_bytes(frame.png)
            p.chmod(0o600)
        return frame, self.b.active_window(), _ms(t0, t1), _ms(t1, t2)

    def _batch(self, actions: list[Action], task: str, feedback: list[str]) -> bool:
        """Run a ready-made list (instant commands). True when a ``done`` was reached."""
        for act in actions:
            res = self._run_one(act, task, feedback)
            if res == "done":
                return True
            if res == "blocked":
                return False
        return False

    def _run_one(self, act: Action, task: str, feedback: list[str]) -> str:
        """Decide and (if allowed) execute one action. Returns "ok" | "blocked" | "done"."""
        if self.stop.check():
            raise _Halt("stopped", self.stop.reason)
        if act.kind == "done":
            self.audit.append("decision", action=action_log(act, self.audit.text_mode), verdict="allow", reasons=["done"])
            return "done"
        win = self._target_window(act)
        d = self.policy.decide(act, win, task)
        self.audit.append(
            "decision", action=action_log(act, self.audit.text_mode), verdict=d.verdict.value,
            level=d.risk.level.name, tags=sorted(d.risk.tags), origin=d.origin, reasons=list(d.reasons),
            window=win.label()[:120] if win else None,
        )
        if d.stop_run:
            raise _Halt("denied", "; ".join(d.reasons))
        if d.verdict is Verdict.DENY:
            feedback.append(f"REFUSED {act.brief()}: {'; '.join(d.reasons)} (remaining actions in this reply were skipped)")
            return "blocked"
        if self.policy.cfg.mode == "dry-run":
            return "ok"
        if d.verdict is Verdict.CONFIRM and not self._confirmed(act, d, win):
            feedback.append(f"DECLINED by user: {act.brief()} (remaining actions in this reply were skipped)")
            return "blocked"
        self._perform(act)
        self._actions_run += 1
        return "ok"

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


__all__ = ["Agent", "AgentConfig", "RunResult", "action_log", "json"]
