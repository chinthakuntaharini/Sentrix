"""
Access control for the Sentrix web dashboard.

Policy
------
* No access token configured (the default, as before):
    - the data endpoints that already existed stay open, exactly as they were;
    - the NEW sensitive endpoints (camera configuration, live previews, evidence
      snapshots) only answer requests that come from this computer itself.
* Access token configured (environment variable SENTRIX_WEB_TOKEN, or the
  `web_access_token` setting):
    - every API endpoint except /api/health and /api/session requires a
      signed-in session (HttpOnly cookie) or an `Authorization: Bearer` header;
    - signed-in users may use the dashboard, including cameras, from other devices.

"This computer" means: the connection comes from a loopback address, the request
was addressed to a loopback host name (which defeats DNS-rebinding pages), and it
did not pass through a proxy.
"""

import hashlib
import hmac
import ipaddress
import os
import threading
import time
from functools import wraps
from typing import Any, Callable, Dict, Optional, Tuple

from flask import jsonify, request, session

LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}
SCOPE_READ, SCOPE_WRITE, SCOPE_CAMERAS = "read", "write", "cameras"

_MAX_FAILURES = 5
_LOCKOUT_SECONDS = 30.0


def _host_only(host_header: str) -> str:
    host = (host_header or "").strip().lower()
    if host.startswith("["):                       # [::1]:5000
        return host[1:host.find("]")] if "]" in host else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class AccessPolicy:
    def __init__(self, token: str = ""):
        self.token = (token or "").strip()
        self._failures: Dict[str, Tuple[int, float]] = {}
        self._lock = threading.Lock()

    # -- configuration --------------------------------------------------

    @property
    def token_required(self) -> bool:
        return bool(self.token)

    def session_secret(self) -> bytes:
        """Key for signing the session cookie; stable across restarts and server instances."""
        if self.token:
            return hashlib.sha256(b"sentrix-web-session:" + self.token.encode("utf-8")).digest()
        return os.urandom(32)

    # -- request inspection ---------------------------------------------

    @staticmethod
    def is_local_request() -> bool:
        try:
            if not ipaddress.ip_address(request.remote_addr or "").is_loopback:
                return False
        except ValueError:
            return False
        if request.headers.get("X-Forwarded-For") or request.headers.get("Forwarded"):
            return False                           # reached us through a proxy: not really local
        return _host_only(request.host) in LOOPBACK_HOSTS

    def is_authenticated(self) -> bool:
        if not self.token:
            return False
        if session.get("sentrix_auth") is True:
            return True
        header = request.headers.get("Authorization", "")
        if header.startswith("Bearer "):
            return hmac.compare_digest(header[7:].strip().encode("utf-8"), self.token.encode("utf-8"))
        return False

    @staticmethod
    def same_origin() -> bool:
        """Reject state-changing requests sent by another web site."""
        origin = request.headers.get("Origin")
        if not origin:
            return True
        return origin.split("://", 1)[-1].lower() == (request.host or "").lower()

    # -- decisions ------------------------------------------------------

    def allows(self, scope: str) -> bool:
        if self.token:
            return self.is_authenticated()
        if scope == SCOPE_CAMERAS:
            return self.is_local_request()
        return True


    def denial(self, scope: str):
        """A Flask response explaining why the request is refused, or None when it is allowed."""
        if request.method not in ("GET", "HEAD", "OPTIONS") and not self.same_origin():
            return jsonify({"status": "error", "code": "cross_origin",
                            "message": "Requests from other sites are not accepted."}), 403
        if self.allows(scope):
            return None
        if self.token:
            return jsonify({"status": "error", "code": "auth_required",
                            "message": "Sign in with the dashboard access token."}), 401
        return jsonify({"status": "error", "code": "local_only",
                        "message": "Cameras, live previews and snapshots are only available on the "
                                   "monitoring computer itself. Set an access token (SENTRIX_WEB_TOKEN) "
                                   "to use them from other devices after signing in."}), 403

    def require(self, scope: str) -> Callable:
        def decorator(view: Callable) -> Callable:
            @wraps(view)
            def wrapper(*args, **kwargs):
                refused = self.denial(scope)
                if refused is not None:
                    return refused
                return view(*args, **kwargs)
            return wrapper
        return decorator

    # -- sign in / out --------------------------------------------------

    def _client_key(self) -> str:
        return request.remote_addr or "unknown"

    def locked_out(self) -> float:
        """Seconds the caller still has to wait after too many wrong tokens (0 = not locked)."""
        with self._lock:
            count, since = self._failures.get(self._client_key(), (0, 0.0))
            if count >= _MAX_FAILURES:
                remaining = _LOCKOUT_SECONDS - (time.time() - since)
                if remaining > 0:
                    return remaining
                self._failures.pop(self._client_key(), None)
        return 0.0

    def login(self, supplied: str) -> bool:
        if not self.token:
            return False
        ok = hmac.compare_digest((supplied or "").strip().encode("utf-8"), self.token.encode("utf-8"))
        with self._lock:
            if ok:
                self._failures.pop(self._client_key(), None)
            else:
                count, _since = self._failures.get(self._client_key(), (0, 0.0))
                self._failures[self._client_key()] = (count + 1, time.time())
                if len(self._failures) > 1000:
                    self._failures.clear()
        if ok:
            session.clear()
            session["sentrix_auth"] = True
            session.permanent = True
        return ok

    @staticmethod
    def logout() -> None:
        session.clear()

    def describe(self) -> Dict[str, Any]:
        """What the current caller may do (drives the UI; contains no secrets)."""
        authenticated = self.is_authenticated()
        return {
            "auth_required": self.token_required,
            "authenticated": authenticated,
            "local": self.is_local_request(),
            "can_read": self.allows(SCOPE_READ),
            "can_write": self.allows(SCOPE_WRITE),
            "can_use_cameras": self.allows(SCOPE_CAMERAS),
        }
