"""Pairing token storage and checks."""

import hmac
import os
import secrets
import time
from collections import defaultdict, deque
from pathlib import Path

TOKEN_PATH = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "pc-remote" / "token"
COOKIE = "pcr"
FAILURE_WINDOW_S = 60
MAX_FAILURES = 30


def load_or_create_token(path: Path = TOKEN_PATH) -> tuple[str, bool]:
    """Return (token, created). A new token is written with mode 600."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        path.chmod(0o600)
        return path.read_text().strip(), False
    token = secrets.token_urlsafe(32)
    with os.fdopen(fd, "w") as handle:
        handle.write(token + "\n")
    return token, True


def matches(candidate: str | None, token: str) -> bool:
    """Constant-time comparison; an absent candidate never matches."""
    if candidate is None:
        return False
    return hmac.compare_digest(candidate.encode(), token.encode())


def cookie_value(header: str | None) -> str | None:
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE:
            return value
    return None


class FailureLimiter:
    """Counts failed auth attempts per client address over a sliding window."""

    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, address: str) -> deque[float]:
        window = self._failures[address]
        cutoff = time.monotonic() - FAILURE_WINDOW_S
        while window and window[0] < cutoff:
            window.popleft()
        return window

    def is_blocked(self, address: str) -> bool:
        return len(self._recent(address)) >= MAX_FAILURES

    def record(self, address: str) -> None:
        self._recent(address).append(time.monotonic())
