"""Secret detection used for logging and for exfiltration blocking."""

from __future__ import annotations

import os
import re

MARK = "[redacted]"
_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|PASSPHRASE|CREDENTIAL)", re.I)
MIN_SECRET_LEN = 8

# Shapes of well-known credentials. Deliberately conservative: a false positive
# only costs a confirmation prompt.
SECRET_SHAPES = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{20,}"),
]


def env_secret_values(env: dict[str, str] | None = None) -> list[str]:
    """Values of environment variables that look like they hold secrets."""
    env = os.environ if env is None else env
    out = []
    for name, val in env.items():
        if _SECRET_NAME.search(name) and len(val) >= MIN_SECRET_LEN:
            out.append(val)
    # Longest first so that redaction of a value never leaves a suffix behind.
    return sorted(set(out), key=len, reverse=True)


def looks_secret(text: str) -> bool:
    return any(p.search(text) for p in SECRET_SHAPES)


def redact(text: str, secrets: list[str] | None = None) -> str:
    """Replace known secret values and credential-shaped tokens."""
    secrets = env_secret_values() if secrets is None else secrets
    for s in secrets:
        text = text.replace(s, MARK)
    for p in SECRET_SHAPES:
        text = p.sub(MARK, text)
    return text
