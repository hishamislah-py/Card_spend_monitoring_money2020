"""Single-user demo login for the AG-101 Agent Spend Monitor POC.

Standard library only. One demo account, read from the environment, and a signed session cookie (HMAC-SHA256)
that ends after 30 minutes without activity: the server re-issues it on every signed-in request. This is demo access
control for a trade-show POC, not production authentication: there is no user database, no password hashing at rest
and no lockout.

    DEMO_USERNAME            login email (default money2020@demo.com)
    DEMO_PASSWORD            login password (default demo@money2020)
    SESSION_SECRET           key that signs session cookies; a random one is made at startup if unset
    SESSION_TIMEOUT_MINUTES  minutes of inactivity before sign-in is needed again (default 30)
    AUTH_ENABLED             "false", "0", "no" or "off" turns login off for local development (default on)
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from http.cookies import CookieError, SimpleCookie
from urllib.parse import quote, urlparse

DEFAULT_USERNAME = "money2020@demo.com"
DEFAULT_PASSWORD = "demo@money2020"
COOKIE_NAME = "ag101_session"
SESSION_TTL_S = 30 * 60
LOGIN_PATH = "/login"
FALSE_WORDS = ("0", "false", "no", "off")
INVALID_LOGIN = "Invalid email or password"


def _b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def safe_next(target):
    """A local path to return to after login, or "/". Refuses anything that could leave the site (open redirect)."""
    if not isinstance(target, str) or not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/"
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc or parsed.path.rstrip("/") in (LOGIN_PATH, "/logout"):
        return "/"
    return target


def login_url(next_path):
    target = safe_next(next_path)
    return LOGIN_PATH if target == "/" else f"{LOGIN_PATH}?next={quote(target, safe='/')}"


class Auth:
    def __init__(self, enabled=True, username=DEFAULT_USERNAME, password=DEFAULT_PASSWORD, secret=None,
                 ttl_s=SESSION_TTL_S, clock=time.time):
        self.enabled = enabled
        self.username = username
        self._password = password
        self._secret = secret.encode("utf-8") if isinstance(secret, str) else (secret or secrets.token_bytes(32))
        self.ttl_s = ttl_s
        self.clock = clock

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        try:
            minutes = int(env.get("SESSION_TIMEOUT_MINUTES", "").strip())
        except ValueError:  # unset, blank or not a number
            minutes = 0
        ttl_s = minutes * 60 if minutes > 0 else SESSION_TTL_S
        return cls(enabled=env.get("AUTH_ENABLED", "true").strip().lower() not in FALSE_WORDS,
                   username=env.get("DEMO_USERNAME") or DEFAULT_USERNAME,
                   password=env.get("DEMO_PASSWORD") or DEFAULT_PASSWORD,
                   secret=env.get("SESSION_SECRET") or None, ttl_s=ttl_s)

    def __repr__(self):  # never show the password or the secret
        return f"Auth(enabled={self.enabled}, username={self.username!r})"

    # ---- credentials

    def check(self, username, password):
        """Constant-time check of both fields. Both comparisons always run, so timing does not show which was wrong."""
        if not isinstance(username, str) or not isinstance(password, str):
            return False
        user_ok = hmac.compare_digest(username.strip().lower().encode("utf-8"), self.username.lower().encode("utf-8"))
        pass_ok = hmac.compare_digest(password.encode("utf-8"), self._password.encode("utf-8"))
        return user_ok & pass_ok

    # ---- session cookie

    def _sign(self, body):
        return _b64(hmac.new(self._secret, body.encode("ascii"), hashlib.sha256).digest())

    def issue(self):
        """A signed session token for the demo user, valid for ttl_s seconds."""
        body = _b64(json.dumps({"sub": self.username, "exp": int(self.clock()) + self.ttl_s}).encode("utf-8"))
        return f"{body}.{self._sign(body)}"

    def verify(self, token):
        """The user name in a valid, unexpired token, or None."""
        try:
            body, sig = token.split(".")
            if not hmac.compare_digest(sig, self._sign(body)):
                return None
            claims = json.loads(_unb64(body))
        except (AttributeError, ValueError, TypeError):
            return None
        if not isinstance(claims, dict) or not isinstance(claims.get("exp"), int) or claims["exp"] <= self.clock():
            return None
        return claims.get("sub") if claims.get("sub") == self.username else None

    def user_from_cookie_header(self, header):
        if not header:
            return None
        try:
            morsel = SimpleCookie(header).get(COOKIE_NAME)
        except CookieError:
            return None
        return self.verify(morsel.value) if morsel else None

    def set_cookie(self):
        return f"{COOKIE_NAME}={self.issue()}; Path=/; Max-Age={self.ttl_s}; HttpOnly; SameSite=Lax"

    @staticmethod
    def clear_cookie():
        return f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
