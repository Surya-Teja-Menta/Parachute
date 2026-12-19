"""One small TOML file so people type ``parachute "task"`` and nothing else.

    ~/.parachute/config.toml

Everything in it is a *default* for a command-line flag; flags always win. The
file can choose providers, speed and recipes. It cannot switch the safety
layer off: there is no such setting, and ``preapprove`` is still limited to
the categories the policy allows.
"""

from __future__ import annotations

import json
import os
import tomllib
from pathlib import Path
from typing import Any

KNOWN = {
    "provider": {"chain", "base_url", "key_env"},
    "defaults": {"live", "strict", "scope", "app", "preapprove", "exclude", "max_side", "settle", "frame_format"},
    "daemon": {"ask_hotkey", "stop_hotkey", "ask_cmd"},
    "recipes": None,  # free-form name = "task"
}


def home() -> Path:
    return Path(os.environ.get("PARACHUTE_HOME", Path.home() / ".parachute"))


def path() -> Path:
    return home() / "config.toml"


def load(p: Path | None = None) -> dict[str, Any]:
    p = p or path()
    if not p.exists():
        return {}
    try:
        data = tomllib.loads(p.read_text())
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise ValueError(f"cannot read {p}: {e}") from None
    for sect, val in data.items():
        if sect not in KNOWN:
            raise ValueError(f"{p}: unknown section [{sect}]")
        if not isinstance(val, dict):
            raise ValueError(f"{p}: [{sect}] must be a table")
        allowed = KNOWN[sect]
        if allowed is not None:
            bad = set(val) - allowed
            if bad:
                raise ValueError(f"{p}: unknown key(s) in [{sect}]: {', '.join(sorted(bad))}")
        elif not all(isinstance(v, str) for v in val.values()):
            raise ValueError(f"{p}: every recipe must be a string")
    return data


def _val(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)  # JSON string escapes are valid TOML basic strings


def dumps(data: dict[str, Any]) -> str:
    out = ["# Parachute config. Flags override these. See `parachute init --help`.\n"]
    for sect, table in data.items():
        out.append(f"[{sect}]")
        for k, v in table.items():
            key = k if k.replace("_", "").replace("-", "").isalnum() else json.dumps(k)
            out.append(f"{key} = {_val(v)}")
        out.append("")
    return "\n".join(out)


def save(data: dict[str, Any], p: Path | None = None) -> Path:
    p = p or path()
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(dumps(data))
    os.replace(tmp, p)
    load(p)  # never leave a file we cannot read back
    return p


def get(cfg: dict[str, Any], sect: str, key: str, default: Any = None) -> Any:
    return cfg.get(sect, {}).get(key, default)
