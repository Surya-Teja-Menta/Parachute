"""The action schema the model must produce, and strict validation of it.

A model reply is untrusted input. Nothing here executes anything; it only turns
text into validated, immutable :class:`Action` objects or raises ActionError.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, replace
from typing import Any

KINDS = frozenset(
    {"move", "click", "double_click", "right_click", "drag", "scroll", "type", "key", "wait", "done"}
)
POINTER_KINDS = frozenset({"move", "click", "double_click", "right_click", "drag", "scroll"})
MAX_TEXT = 2000
MAX_BATCH = 5
MAX_WAIT = 10.0
_KEYS_RE = re.compile(r"^[A-Za-z0-9_+\-]{1,40}$")


class ActionError(ValueError):
    """The model produced something that is not a valid action."""


@dataclass(frozen=True)
class Action:
    kind: str
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    text: str = ""
    keys: str = ""
    amount: int = 0  # scroll: positive = down
    seconds: float = 0.0
    target: str = ""  # what the model says is under the pointer. UNTRUSTED.
    origin: str = "unknown"  # "user" | "screen" | "unknown". Self-reported, verified by policy.
    evidence: str = ""  # quote from the user's task backing origin == "user"

    def brief(self) -> str:
        if self.kind == "type":
            return f"type[{len(self.text)} chars]"
        if self.kind == "key":
            return f"key {self.keys}"
        if self.kind == "scroll":
            return f"scroll {self.amount:+d} at ({self.x},{self.y})"
        if self.kind == "drag":
            return f"drag ({self.x},{self.y})->({self.x2},{self.y2})"
        if self.kind in POINTER_KINDS:
            return f"{self.kind} ({self.x},{self.y})" + (f" '{self.target}'" if self.target else "")
        if self.kind == "wait":
            return f"wait {self.seconds:g}s"
        return self.kind


@dataclass(frozen=True)
class Reply:
    actions: tuple[Action, ...]
    say: str = ""
    done: bool = False


def _int(v: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ActionError(f"{name} must be a number")
    if not math.isfinite(v):
        raise ActionError(f"{name} must be finite")
    n = int(round(v))
    if not lo <= n <= hi:
        raise ActionError(f"{name}={n} is outside {lo}..{hi}")
    return n


def _str(v: Any, name: str, cap: int) -> str:
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ActionError(f"{name} must be a string")
    if len(v) > cap:
        raise ActionError(f"{name} longer than {cap} characters")
    return v


def parse_action(d: Any, size: tuple[int, int]) -> Action:
    """Validate one action dict against a frame of ``size`` = (width, height)."""
    if not isinstance(d, dict):
        raise ActionError("action must be an object")
    kind = d.get("kind")
    if kind not in KINDS:
        raise ActionError(f"unknown action kind {kind!r}")
    w, h = size
    why = d.get("why")
    origin = why if why in ("user", "screen") else "unknown"
    common = {
        "target": _str(d.get("target"), "target", 200),
        "origin": origin,
        "evidence": _str(d.get("evidence"), "evidence", 300),
    }
    if kind in POINTER_KINDS:
        x = _int(d.get("x"), "x", 0, w - 1)
        y = _int(d.get("y"), "y", 0, h - 1)
        extra: dict[str, Any] = {}
        if kind == "drag":
            extra["x2"] = _int(d.get("x2"), "x2", 0, w - 1)
            extra["y2"] = _int(d.get("y2"), "y2", 0, h - 1)
        if kind == "scroll":
            extra["amount"] = _int(d.get("amount", 3), "amount", -50, 50)
            if extra["amount"] == 0:
                raise ActionError("scroll amount must not be 0")
        return Action(kind=kind, x=x, y=y, **extra, **common)
    if kind == "type":
        text = _str(d.get("text"), "text", MAX_TEXT)
        if not text:
            raise ActionError("type needs non-empty text")
        return Action(kind=kind, text=text, **common)
    if kind == "key":
        keys = _str(d.get("keys"), "keys", 40)
        if not _KEYS_RE.match(keys):
            raise ActionError(f"invalid key combination {keys!r}")
        return Action(kind=kind, keys=keys, **common)
    if kind == "wait":
        s = d.get("seconds", 1)
        if isinstance(s, bool) or not isinstance(s, (int, float)) or not 0 < s <= MAX_WAIT:
            raise ActionError(f"wait seconds must be in (0, {MAX_WAIT:g}]")
        return Action(kind=kind, seconds=float(s), **common)
    return Action(kind="done", **common)


def extract_json(text: str) -> Any:
    """Return the first JSON object found in ``text`` (tolerates code fences/prose)."""
    dec = json.JSONDecoder()
    i = text.find("{")
    while i != -1:
        try:
            obj, _ = dec.raw_decode(text[i:])
            return obj
        except json.JSONDecodeError:
            i = text.find("{", i + 1)
    raise ActionError("no JSON object in model reply")


def parse_reply(text: str, size: tuple[int, int]) -> Reply:
    obj = extract_json(text)
    if not isinstance(obj, dict):
        raise ActionError("reply must be a JSON object")
    raw = obj.get("actions")
    if not isinstance(raw, list):
        raise ActionError("reply.actions must be a list")
    if len(raw) > MAX_BATCH:
        raise ActionError(f"at most {MAX_BATCH} actions per reply (got {len(raw)})")
    actions = tuple(parse_action(a, size) for a in raw)
    say = obj.get("say", "")
    say = say[:300] if isinstance(say, str) else ""
    done = bool(obj.get("done")) or any(a.kind == "done" for a in actions)
    return Reply(actions=actions, say=say, done=done)


def rescale(a: Action, factor: float) -> Action:
    """Map an action from the (possibly downscaled) frame to real screen pixels."""
    if factor == 1.0:
        return a

    def s(v: int | None) -> int | None:
        return None if v is None else int(round(v * factor))

    return replace(a, x=s(a.x), y=s(a.y), x2=s(a.x2), y2=s(a.y2))
