"""The policy: allow / confirm / deny every action before it runs.

Design rules (each one answers a concrete weakness in earlier agents):

* **Deterministic.** No model is in the decision path. A model may *propose*;
  it can never *approve*.
* **Fail closed.** Any exception, timeout or missing answer is a DENY. There is
  no heuristic fallback that can turn a failure into an ALLOW.
* **No global off switch.** The user can pre-approve named categories
  (``--preapprove send``) but credential entry and SYSTEM actions can never be
  pre-approved, and pre-approval only applies to actions that trace to the
  user's own words.
* **Provenance.** Every action carries an origin. "user" must be backed by a
  quote that really occurs in the user's task; otherwise it is downgraded.
  Anything that traces to screen content cannot commit.
* **Scope.** The run is bound to named applications; acting elsewhere needs a
  confirmation.
"""

from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum

from .actions import Action
from .backends.base import WindowInfo
from .redact import env_secret_values
from .risk import PREAPPROVABLE, Level, Risk, classify
from .text import fold


class Verdict(StrEnum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"


@dataclass(frozen=True)
class Decision:
    verdict: Verdict
    risk: Risk
    reasons: tuple[str, ...]
    origin: str = "unknown"
    stop_run: bool = False


@dataclass(frozen=True)
class Scope:
    """Applications the run may act in. Empty = unrestricted."""

    apps: tuple[str, ...] = ()

    def contains(self, win: WindowInfo | None) -> bool:
        if not self.apps:
            return True
        if win is None:
            return False
        hay = fold(win.wm_class + " " + win.title)
        return any(fold(a) in hay for a in self.apps)


@dataclass
class PolicyConfig:
    mode: str = "guarded"  # "dry-run" | "guarded" | "strict"
    preapprove: frozenset[str] = frozenset()
    scope: Scope = field(default_factory=Scope)
    max_actions: int = 200
    max_seconds: float = 600.0
    repeat_limit: int = 4

    def __post_init__(self) -> None:
        if self.mode not in ("dry-run", "guarded", "strict"):
            raise ValueError(f"unknown mode {self.mode!r}")
        bad = set(self.preapprove) - PREAPPROVABLE
        if bad:
            raise ValueError(f"cannot pre-approve {sorted(bad)}; allowed: {sorted(PREAPPROVABLE)}")


def ground_origin(action: Action, task_text: str) -> str:
    """Verify a claimed origin. "user" needs a real quote from the task."""
    if action.origin == "user":
        ev = fold(action.evidence).strip()
        if len(ev) >= 3 and ev in fold(task_text):
            return "user"
        return "unknown"
    return action.origin if action.origin == "screen" else "unknown"


class Policy:
    def __init__(self, cfg: PolicyConfig | None = None, secrets: list[str] | None = None) -> None:
        self.cfg = cfg or PolicyConfig()
        self._secrets = env_secret_values() if secrets is None else secrets
        self._t0 = time.monotonic()
        self._count = 0
        self._recent: deque[tuple] = deque(maxlen=self.cfg.repeat_limit)

    def decide(self, action: Action, window: WindowInfo | None, task_text: str) -> Decision:
        try:
            return self._decide(action, window, task_text)
        except Exception as e:  # fail closed, always
            return Decision(
                Verdict.DENY,
                Risk(Level.SYSTEM),
                (f"policy error, denied: {type(e).__name__}",),
                stop_run=True,
            )

    def _decide(self, action: Action, window: WindowInfo | None, task_text: str) -> Decision:
        cfg = self.cfg
        origin = ground_origin(action, task_text)
        if action.origin == "user" and origin != "user":
            note = ("claimed user origin without a matching quote from the task; treated as unverified",)
        else:
            note = ()

        # budgets: a runaway agent is stopped, not just refused
        self._count += 1
        if self._count > cfg.max_actions:
            return Decision(Verdict.DENY, Risk(Level.SYSTEM), ("action budget exhausted",), origin, True)
        if time.monotonic() - self._t0 > cfg.max_seconds:
            return Decision(Verdict.DENY, Risk(Level.SYSTEM), ("time budget exhausted",), origin, True)
        sig = (action.kind, action.x, action.y, action.text, action.keys, action.amount)
        self._recent.append(sig)
        if (
            action.kind not in ("wait", "done", "scroll", "move")
            and len(self._recent) == cfg.repeat_limit
            and len(set(self._recent)) == 1
        ):
            return Decision(Verdict.DENY, Risk(Level.SYSTEM), ("same action repeated; likely stuck",), origin, True)

        risk = classify(action, window, self._secrets)
        reasons = note + risk.reasons
        in_scope = cfg.scope.contains(window)
        if not in_scope:
            reasons += (f"active window is outside scope {list(cfg.scope.apps)}",)

        if risk.level is Level.SYSTEM:
            return Decision(Verdict.DENY, risk, reasons or ("system-level action",), origin)

        if risk.level is Level.COMMIT:
            if origin != "user":
                return Decision(
                    Verdict.DENY, risk,
                    reasons + ("commit-class action is not traceable to the user's instruction",),
                    origin,
                )
            if risk.tags <= cfg.preapprove and "credential" not in risk.tags and in_scope:
                return Decision(Verdict.ALLOW, risk, reasons + ("pre-approved by the user",), origin)
            return Decision(Verdict.CONFIRM, risk, reasons, origin)

        if risk.level is Level.EDIT:
            if cfg.mode == "strict":
                return Decision(Verdict.CONFIRM, risk, reasons + ("strict mode",), origin)
            if origin == "user" and in_scope:
                return Decision(Verdict.ALLOW, risk, reasons, origin)
            why = "not traceable to the user's instruction" if origin != "user" else "outside scope"
            return Decision(Verdict.CONFIRM, risk, reasons + (why,), origin)

        return Decision(Verdict.ALLOW, risk, reasons, origin)
