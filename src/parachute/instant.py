"""Model-free commands for the things that should be instant.

"scroll down" does not need a vision model. These run through exactly the same
policy as everything else, with origin "user" (the user typed or said them).
"""

from __future__ import annotations

import re
from dataclasses import replace

from .actions import Action

_SCROLL = re.compile(r"^scroll (up|down)(?: (\d{1,2}))?$")
_PRESS = re.compile(r"^press ([a-z0-9+_\-]{1,40})$")
_WAIT = re.compile(r"^wait (\d{1,2})(?: seconds?)?$")


def parse_instant(task: str, size: tuple[int, int]) -> list[Action] | None:
    t = " ".join(task.lower().split())
    base = Action(kind="done", origin="user", evidence=task.strip())
    if m := _SCROLL.match(t):
        n = int(m.group(2) or 5) or 5
        amount = n if m.group(1) == "down" else -n
        return [replace(base, kind="scroll", x=size[0] // 2, y=size[1] // 2, amount=amount)]
    if m := _PRESS.match(t):
        return [replace(base, kind="key", keys=m.group(1))]
    if m := _WAIT.match(t):
        return [replace(base, kind="wait", seconds=min(float(m.group(1)), 10.0))]
    return None
