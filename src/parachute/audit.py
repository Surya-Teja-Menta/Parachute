"""A tamper-evident, privacy-preserving audit log.

Every record carries the SHA-256 of the previous record, so editing, reordering
or deleting anything except the tail is detectable by ``verify``. Tail
truncation is detected if you keep the head hash that the run printed (pass it
as ``expect_head``).

Privacy: by default typed text is *not* stored, only its length and a short
hash (``text_mode="hash"``). Screenshots are never stored; only their hash.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Any

from .redact import redact

GENESIS = "0" * 64
TEXT_MODES = ("hash", "redacted", "none")


def _canon(obj: Any) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def text_view(text: str, mode: str) -> dict[str, Any]:
    """How a piece of typed text is represented in the log."""
    d: dict[str, Any] = {"len": len(text)}
    if mode == "hash":
        d["sha256_8"] = hashlib.sha256(text.encode()).hexdigest()[:8]
    elif mode == "redacted":
        d["text"] = redact(text)
    return d


class AuditLog:
    def __init__(self, path: str | Path, text_mode: str = "hash") -> None:
        if text_mode not in TEXT_MODES:
            raise ValueError(f"text_mode must be one of {TEXT_MODES}")
        self.path = Path(path)
        self.text_mode = text_mode
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._seq = 0
        self.head = GENESIS
        # 0600: the log still describes what you did, even without typed text.
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        self._f = os.fdopen(fd, "a", encoding="utf-8")

    def append(self, kind: str, **data: Any) -> dict[str, Any]:
        rec = {"seq": self._seq, "ts": round(time.time(), 3), "kind": kind, "data": data, "prev": self.head}
        rec["hash"] = hashlib.sha256(self.head.encode() + _canon({k: v for k, v in rec.items() if k != "hash"})).hexdigest()
        self._f.write(json.dumps(rec, sort_keys=True, ensure_ascii=True) + "\n")
        self._f.flush()
        self.head = rec["hash"]
        self._seq += 1
        return rec

    def close(self) -> None:
        self._f.close()


def verify(path: str | Path, expect_head: str | None = None) -> tuple[bool, int, str]:
    """Return (ok, records_checked, message)."""
    prev = GENESIS
    n = 0
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError as e:
        return False, 0, f"cannot read log: {e}"
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
            claimed = rec.pop("hash")
        except (json.JSONDecodeError, KeyError):
            return False, n, f"record {i}: unparseable"
        if rec.get("prev") != prev:
            return False, n, f"record {i}: chain broken (a record was removed, reordered or inserted)"
        if rec.get("seq") != n:
            return False, n, f"record {i}: sequence gap"
        calc = hashlib.sha256(prev.encode() + _canon(rec)).hexdigest()
        if calc != claimed:
            return False, n, f"record {i}: content was modified"
        prev = claimed
        n += 1
    if n == 0:
        return False, 0, "log is empty"
    if expect_head is not None and prev != expect_head:
        return False, n, "head hash differs from the one recorded at the end of the run (tail truncated or extended)"
    return True, n, "ok"
