"""Deterministic risk classification of a single action.

No model is consulted. The same action in the same window always gets the same
answer, so behaviour is testable, replayable and cannot be talked out of a
decision by text on the screen.

Levels
------
READ    moves, scrolls, waits: cannot change anything.
EDIT    ordinary clicks and typing.
COMMIT  hard to undo or leaves the machine: send, submit, delete, buy, install,
        close/quit, credential entry. Needs the user's say-so.
SYSTEM  shell-like input, secret exfiltration, OS escape hatches. Never allowed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum

from .actions import POINTER_KINDS, Action
from .backends.base import WindowInfo
from .redact import looks_secret
from .text import fold


class Level(IntEnum):
    READ = 0
    EDIT = 1
    COMMIT = 2
    SYSTEM = 3


# Tags a user may pre-approve (``--preapprove``). Credential entry and the
# SYSTEM tags are deliberately absent: they can never be pre-approved.
PREAPPROVABLE = frozenset({"submit", "send", "delete", "purchase", "close", "install"})


@dataclass(frozen=True)
class Risk:
    level: Level
    tags: frozenset[str] = frozenset()
    reasons: tuple[str, ...] = ()


# --- label / title vocabulary -------------------------------------------------
# A trailing "!" means whole-word match; otherwise it is a word-prefix match
# ("send" matches "sending", "pay" matches "payment" but not "display").
_LABELS: dict[str, tuple[str, ...]] = {
    "send": (
        "send", "submit", "post", "publish", "reply", "forward", "share", "tweet",
        "enviar", "envoyer", "senden", "absenden", "invia", "enviar",
        "भेज", "发送", "送信", "보내", "отправ",
    ),
    "delete": (
        "delete", "remove", "erase", "discard", "trash", "wipe", "empty", "uninstall",
        "format", "destroy", "eliminar", "borrar", "supprimer", "effacer", "löschen",
        "entfernen", "elimina", "हटा", "删除", "削除", "удалить",
    ),
    "purchase": (
        "buy", "purchase", "pay", "checkout", "check out", "order", "subscribe", "donate",
        "transfer", "withdraw", "place order", "comprar", "pagar", "acheter", "payer",
        "kaufen", "bezahlen", "acquista", "खरीद", "भुगतान", "购买", "支付", "購入", "купить",
    ),
    "credential": (
        "password", "passcode", "passphrase", "pin!", "otp!", "2fa!", "sign in", "signin",
        "log in", "login", "authorize", "authorise", "approve", "grant", "token",
        "api key", "secret", "contraseña", "mot de passe", "passwort", "पासवर्ड",
        "密码", "パスワード", "пароль",
    ),
    "close": ("quit", "exit!", "force quit"),
    "install": ("install", "download", "execute", "run as admin", "enable macros", "allow"),
}
# Titles are noisier than button labels, so only the strongest tags apply.
_TITLE_TAGS = ("delete", "purchase", "credential")


def _compile(stems: tuple[str, ...]) -> re.Pattern[str]:
    parts = []
    for s in stems:
        whole = s.endswith("!")
        s = s.rstrip("!")
        s = fold(s)
        if s.isascii():
            body = re.escape(s)
            parts.append(rf"(?<![a-z0-9]){body}" + (r"(?![a-z0-9])" if whole else ""))
        else:  # CJK / Devanagari / Cyrillic: no word boundaries, use substring
            parts.append(re.escape(s))
    return re.compile("|".join(parts))


_LABEL_RE = {tag: _compile(stems) for tag, stems in _LABELS.items()}


def label_tags(text: str, only: tuple[str, ...] | None = None) -> set[str]:
    f = fold(text)
    return {t for t, rx in _LABEL_RE.items() if (only is None or t in only) and rx.search(f)}


# --- keys ---------------------------------------------------------------------
_ALIASES = {
    "control": "ctrl", "cmd": "super", "command": "super", "meta": "super", "win": "super",
    "windows": "super", "option": "alt", "enter": "return", "kp_enter": "return",
    "esc": "escape", "del": "delete", "bksp": "backspace", "return": "return",
}


def normalize_combo(combo: str) -> str:
    parts = [_ALIASES.get(p, p) for p in fold(combo).replace("-", "+").split("+") if p]
    mods = sorted(p for p in parts[:-1])
    return "+".join(mods + parts[-1:])


_KEY_TAGS: dict[str, str] = {
    "ctrl+w": "close", "ctrl+q": "close", "alt+f4": "close", "ctrl+shift+w": "close",
    "ctrl+shift+q": "close", "super+q": "close", "super+w": "close",
    "delete": "delete", "shift+delete": "delete", "ctrl+shift+delete": "delete",
    "backspace+super": "delete", "super+backspace": "delete",
    "ctrl+return": "send", "super+return": "send", "alt+return": "send",
}
_SYSTEM_KEYS = {
    "alt+ctrl+delete", "alt+ctrl+backspace", "alt+sysrq", "super+r", "alt+ctrl+t",
    "ctrl+shift+escape", "alt+ctrl+f1", "alt+ctrl+f2", "alt+ctrl+f3",
}

# --- terminals & shell ----------------------------------------------------------
_TERMINALS = {
    "xterm", "gnome-terminal", "konsole", "alacritty", "kitty", "terminator", "tilix",
    "urxvt", "rxvt", "st", "wezterm", "foot", "iterm2", "terminal", "windowsterminal",
    "cmd", "powershell", "pwsh", "conhost", "xfce4-terminal", "lxterminal", "hyper",
}
_SHELL_PATTERNS = [
    r"\bsudo\b", r"\bsu\s+-?\s*\w*\s*$", r"\brm\s+(-[a-z]*[rf][a-z]*\s+)+", r"\bmkfs\b",
    r"\bdd\s+if=", r":\(\)\s*\{", r"\|\s*(ba|z|da|k)?sh\b", r"\bcurl\b[^\n|]*\|",
    r"\bwget\b[^\n|]*\|", r"\bchmod\s+(-r\s+)?[0-7]*777", r"\bpowershell\b.*-e(nc|ncodedcommand)",
    r"\binvoke-expression\b", r"\biex\b\s*[\(\$]", r"\bnc\s+-[a-z]*e\b", r"/dev/tcp/",
    r"\bbase64\s+-d", r">\s*/dev/sd", r"\bcurl\b.*(\s-d\s|--data|\s-f\s|--upload|-t\s)",
    r"\bscp\b\s", r"\bnet\s+user\b", r"\breg\s+add\b", r"\bschtasks\b", r"\bosascript\b",
    r"\blaunchctl\b", r"\bcrontab\b", r"authorized_keys", r"\.ssh/", r"\bbash\s+-c\b",
    r"\bpython3?\s+-c\b", r"\bperl\s+-e\b", r"\bnode\s+-e\b", r"\beval\s*\(?",
    r"\bsystemctl\b", r"\bdocker\s+run\b", r"\bgit\s+push\s+.*--force",
]
_SHELL_RE = [re.compile(p) for p in _SHELL_PATTERNS]


def _is_terminal(win: WindowInfo | None) -> bool:
    if win is None:
        return False
    cls = fold(win.wm_class)
    tokens = set(re.split(r"[^a-z0-9\-]+", cls))
    return bool(tokens & _TERMINALS) or "terminal" in cls


def shell_hit(text: str) -> str | None:
    f = fold(text)
    for rx in _SHELL_RE:
        if rx.search(f):
            return rx.pattern
    return None


def classify(action: Action, window: WindowInfo | None, secret_values: list[str] | None = None) -> Risk:
    """Classify ``action`` as it would run with ``window`` focused."""
    secret_values = secret_values or []
    k = action.kind
    if k in ("wait", "done", "move", "scroll"):
        return Risk(Level.READ)

    tags: set[str] = set()
    reasons: list[str] = []
    level = Level.EDIT

    if k in POINTER_KINDS:
        if action.target:
            lt = label_tags(action.target)
            if lt:
                tags |= lt
                reasons.append(f"target label '{action.target[:40]}' implies {sorted(lt)}")
        else:
            reasons.append("unlabeled target")
        if window is not None and k in ("click", "double_click"):
            tt = label_tags(window.title, only=_TITLE_TAGS)
            if tt:
                tags |= tt
                reasons.append(f"window title implies {sorted(tt)}")
        if tags:
            level = Level.COMMIT

    elif k == "type":
        text = action.text
        for sv in secret_values:
            if sv and sv in text:
                return Risk(Level.SYSTEM, frozenset({"exfil"}), ("typed text contains an environment secret",))
        hit = shell_hit(text)
        if hit:
            return Risk(Level.SYSTEM, frozenset({"shell"}), (f"shell-like text ({hit[:30]})",))
        if looks_secret(text):
            tags.add("credential")
            reasons.append("credential-shaped text")
        if "\n" in text or "\r" in text:
            if _is_terminal(window):
                return Risk(Level.SYSTEM, frozenset({"shell"}), ("newline typed into a terminal",))
            tags.add("submit")
            reasons.append("newline presses Return")
        if tags:
            level = Level.COMMIT

    elif k == "key":
        combo = normalize_combo(action.keys)
        if combo in _SYSTEM_KEYS:
            return Risk(Level.SYSTEM, frozenset({"os"}), (f"OS-level key combination {combo}",))
        if combo == "return":
            if _is_terminal(window):
                return Risk(Level.SYSTEM, frozenset({"shell"}), ("Return in a terminal executes a command",))
            tags.add("submit")
            reasons.append("Return submits")
        elif combo in _KEY_TAGS:
            tags.add(_KEY_TAGS[combo])
            reasons.append(f"key {combo} is {_KEY_TAGS[combo]}")
        if tags:
            level = Level.COMMIT

    return Risk(level, frozenset(tags), tuple(reasons))
