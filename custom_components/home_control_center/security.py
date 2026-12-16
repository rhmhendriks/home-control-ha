"""Short-lived pairing authorizations and hashed device credentials."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time

_LOGGER = logging.getLogger(__name__)

# Unambiguous 32-character alphabet (no 0/O/1/I/L) for easy touchscreen entry.
PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIRING_CODE_LEN = 8
PAIRING_TTL_SECONDS = 300
MAX_ATTEMPTS_PER_MINUTE = 20


def digest(value: str) -> str:
    """Hash a high-entropy secret with SHA-256 for storage or comparison."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_code(code: object) -> str | None:
    """Normalize a user-entered pairing code by stripping spaces/hyphens and uppercasing."""
    if not isinstance(code, str) or len(code) > 64:
        return None
    cleaned = code.replace("-", "").replace(" ", "").strip().upper()
    if len(cleaned) != PAIRING_CODE_LEN:
        return None
    if any(ch not in PAIRING_ALPHABET for ch in cleaned):
        return None
    return cleaned


class Pairing:
    """Single-use pairing codes and sessions with a bounded global attempt budget."""

    def __init__(self, clock=time.monotonic) -> None:
        """Initialize pairing state with an injectable monotonic clock for testing."""
        self.clock = clock
        self.code: tuple[str, float] | None = None
        self.sessions: dict[str, float] = {}
        self.attempts: list[float] = []

    def issue(self) -> str:
        """Generate a new 8-character pairing code (XXXX-XXXX), invalidating prior codes/sessions."""
        raw = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(PAIRING_CODE_LEN))
        self.code = (digest(raw), self.clock() + PAIRING_TTL_SECONDS)
        self.sessions.clear()
        _LOGGER.info("Issued new Home Control Center pairing code (valid %ds)", PAIRING_TTL_SECONDS)
        return f"{raw[:4]}-{raw[4:]}"

    def exchange(self, code: object) -> str | None:
        """Exchange a one-time pairing code for a temporary claim session token."""
        now = self.clock()
        self.attempts = [t for t in self.attempts if now - t < 60]
        if len(self.attempts) >= MAX_ATTEMPTS_PER_MINUTE:
            _LOGGER.warning("Pairing attempt rejected: rate limit exceeded")
            return None
        self.attempts.append(now)

        normalized = normalize_code(code)
        if not normalized or not self.code:
            return None

        expected, expiry = self.code
        if now >= expiry or not hmac.compare_digest(digest(normalized), expected):
            return None

        self.code = None
        self.sessions.clear()
        session = secrets.token_urlsafe(32)
        self.sessions[digest(session)] = now + PAIRING_TTL_SECONDS
        _LOGGER.info("Pairing code exchanged for temporary claim session")
        return session

    def valid_session(self, session: object) -> bool:
        """Return True if the temporary claim session is still valid."""
        if not isinstance(session, str) or len(session) > 128:
            return False
        key = digest(session)
        expiry = self.sessions.get(key, 0.0)
        if self.clock() >= expiry:
            self.sessions.pop(key, None)
            return False
        return True

    def consume(self, session: str) -> None:
        """Invalidate an accepted pairing session."""
        self.sessions.pop(digest(session), None)
