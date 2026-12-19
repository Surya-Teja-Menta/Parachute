"""Pull complete actions out of a model reply *while it is still streaming*.

Waiting for a whole reply before acting wastes the time the model spends
writing actions 2..5. This scanner watches the text arrive and yields each
action object the moment its closing brace appears, so the agent can start on
action 1 while the model is still writing action 2.

It only finds object boundaries; every object still goes through the strict
validator and the policy exactly as before.
"""

from __future__ import annotations

import json
import re

_KEY = re.compile(r'"actions"\s*:\s*\[')


class StreamError(ValueError):
    pass


class ActionStream:
    def __init__(self) -> None:
        self.buf = ""
        self._pos = 0
        self._in_array = False
        self._done = False
        self._depth = 0
        self._in_str = False
        self._esc = False
        self._start = -1
        self.error: str | None = None

    @property
    def finished(self) -> bool:
        return self._done or self.error is not None

    def feed(self, chunk: str) -> list[dict]:
        self.buf += chunk
        out: list[dict] = []
        if self.error:
            return out
        if not self._in_array and not self._done:
            m = _KEY.search(self.buf)
            if not m:
                return out
            self._in_array = True
            self._pos = m.end()
        i = self._pos
        buf = self.buf
        n = len(buf)
        while i < n and self._in_array:
            c = buf[i]
            if self._depth == 0:
                if c == "{":
                    self._depth, self._start, self._in_str, self._esc = 1, i, False, False
                elif c == "]":
                    self._in_array, self._done = False, True
                elif not (c.isspace() or c == ","):
                    self.error = f"unexpected {c!r} in actions list"
                    break
            else:
                if self._in_str:
                    if self._esc:
                        self._esc = False
                    elif c == "\\":
                        self._esc = True
                    elif c == '"':
                        self._in_str = False
                elif c == '"':
                    self._in_str = True
                elif c == "{":
                    self._depth += 1
                elif c == "}":
                    self._depth -= 1
                    if self._depth == 0:
                        try:
                            obj = json.loads(buf[self._start : i + 1])
                        except json.JSONDecodeError:
                            self.error = "malformed action object"
                            break
                        out.append(obj)
            i += 1
        self._pos = i
        return out
