"""Provider plumbing: stdlib HTTP, bounded retries, secrets never in errors."""

from __future__ import annotations

import ipaddress
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Protocol

from ..redact import redact


class ProviderError(RuntimeError):
    pass


class Provider(Protocol):
    def decide(self, system: str, user_text: str, png: bytes | None) -> str:
        """Return the model's raw text reply."""
        ...


_RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}


def _is_loopback(host: str) -> bool:
    if host in ("localhost",):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_url(url: str, allow_insecure: bool = False) -> None:
    """Screenshots of your screen must not cross the network in cleartext."""
    u = urllib.parse.urlparse(url)
    if u.scheme == "https":
        return
    if u.scheme == "http" and (allow_insecure or _is_loopback(u.hostname or "")):
        return
    raise ProviderError(
        f"refusing to send screenshots to {u.scheme}://{u.hostname} in cleartext "
        "(use https, a loopback address, or --allow-insecure-http)"
    )


def post_json(
    url: str,
    headers: dict[str, str],
    body: dict,
    timeout: float = 60.0,
    retries: int = 2,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    data = json.dumps(body).encode()
    last = "unknown error"
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            snippet = redact(e.read(400).decode("utf-8", "replace"))
            last = f"HTTP {e.code}: {snippet}"
            if e.code not in _RETRY_STATUS:
                raise ProviderError(last) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = redact(f"network error: {getattr(e, 'reason', e)}")
        except json.JSONDecodeError:
            raise ProviderError("provider returned non-JSON") from None
        if attempt < retries:
            sleep(0.5 * 2**attempt)
    raise ProviderError(f"giving up after {retries + 1} attempts: {last}")


def read_key(key_env: str | None) -> str | None:
    """Keys come from the environment at call time and are never stored."""
    if not key_env:
        return None
    v = os.environ.get(key_env)
    if not v:
        raise ProviderError(f"environment variable {key_env} is not set")
    return v
