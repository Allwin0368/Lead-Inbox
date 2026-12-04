"""Server-side PIN verification, HTTP-only session management, CSRF, and rate limiting."""

from __future__ import annotations

from collections import defaultdict, deque
from functools import wraps
import hashlib
import hmac
import secrets
import threading
import time
from typing import Callable

from flask import current_app, jsonify, redirect, request, session, url_for


class PinRateLimiter:
    """In-memory sliding-window rate limiter for failed PIN verification attempts."""

    def __init__(self) -> None:
        self._attempts: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def is_limited(self, key: str, max_attempts: int, window_seconds: int) -> tuple[bool, int]:
        """Return (is_limited, retry_after_seconds) for the given client key."""
        if max_attempts <= 0 or window_seconds <= 0:
            return False, 0

        now = time.monotonic()
        cutoff = now - window_seconds
        with self._lock:
            bucket = self._attempts[key]
            self._prune(bucket, cutoff)
            if len(bucket) >= max_attempts:
                retry_after = max(1, int(bucket[0] + window_seconds - now) + 1)
                return True, retry_after
            return False, 0

    def record_failure(self, key: str, window_seconds: int) -> None:
        """Record a failed attempt timestamp."""
        now = time.monotonic()
        cutoff = now - max(window_seconds, 1)
        with self._lock:
            bucket = self._attempts[key]
            self._prune(bucket, cutoff)
            bucket.append(now)

    def reset(self, key: str) -> None:
        """Clear failed attempts for a client after successful verification."""
        with self._lock:
            self._attempts.pop(key, None)


def get_expected_pin() -> str:
    """Read the expected team PIN from server configuration / environment."""
    configured = current_app.config.get("INBOX_PIN") or current_app.config.get(
        "LEAD_INBOX_PIN"
    )
    if configured is None:
        return ""
    return str(configured).strip()


def verify_pin(submitted_pin: str, expected_pin: str) -> bool:
    """Verify the submitted PIN in constant time without revealing digit-level matches."""
    if not submitted_pin or not expected_pin:
        return False

    submitted_digest = hashlib.sha256(submitted_pin.encode("utf-8")).digest()
    expected_digest = hashlib.sha256(expected_pin.encode("utf-8")).digest()
    return hmac.compare_digest(submitted_digest, expected_digest)


def get_csrf_token() -> str:
    """Return the current session's CSRF token, creating one if absent."""
    token = session.get("csrf_token")
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf_token(submitted_token: str | None) -> bool:
    """Validate a submitted CSRF token against the session token."""
    expected_token = session.get("csrf_token")
    if not isinstance(expected_token, str) or not expected_token:
        return False
    if not isinstance(submitted_token, str) or not submitted_token:
        return False
    return hmac.compare_digest(submitted_token, expected_token)


def is_authenticated() -> bool:
    """Check whether the current request carries a valid, unexpired authenticated session."""
    if session.get("authenticated") is not True:
        return False

    authenticated_at = session.get("authenticated_at")
    if not isinstance(authenticated_at, (int, float)):
        return False

    lifetime = current_app.config["PERMANENT_SESSION_LIFETIME"].total_seconds()
    if (time.time() - authenticated_at) > lifetime:
        session.clear()
        return False

    return True


def mark_authenticated() -> None:
    """Promote the session to authenticated and rotate its CSRF token."""
    session.clear()
    session.permanent = True
    session["authenticated"] = True
    session["authenticated_at"] = int(time.time())
    session["csrf_token"] = secrets.token_urlsafe(32)


def clear_authentication() -> None:
    """Clear all authentication state from the session."""
    session.clear()


def get_client_key() -> str:
    """Derive a rate-limiter key from the request origin address."""
    return request.remote_addr or "unknown"


def require_inbox_session(view_fn: Callable) -> Callable:
    """Protect routes so unauthenticated visitors are redirected to the PIN page."""

    @wraps(view_fn)
    def wrapped(*args, **kwargs):
        if not is_authenticated():
            return redirect(url_for("main.unlock_page"))
        return view_fn(*args, **kwargs)

    return wrapped


def require_inbox_api_session(view_fn: Callable) -> Callable:
    """Protect JSON inbox endpoints with an HTTP 401 when unauthenticated."""

    @wraps(view_fn)
    def wrapped(*args, **kwargs):
        if not is_authenticated():
            return (
                jsonify(
                    {
                        "ok": False,
                        "code": "unauthorized",
                        "message": "Your inbox session expired. Unlock the inbox to continue.",
                        "redirectTo": url_for("main.unlock_page"),
                    }
                ),
                401,
            )
        return view_fn(*args, **kwargs)

    return wrapped
