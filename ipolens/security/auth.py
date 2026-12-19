"""Authentication and role-based access control.

Two modes (IPOLENS_AUTH):
  token  (default) signed bearer tokens issued by /api/auth/login. Demo users exist only when
         IPOLENS_ENV != production, so in production this mode has no local accounts.
  proxy  the bank's identity provider authenticates the user in front of IPOLens (oauth2-proxy,
         an API gateway or an OpenShift OAuth proxy). The proxy forwards the identity in headers,
         which are trusted ONLY when the connection comes from IPOLENS_TRUSTED_PROXIES. IdP groups
         map to IPOLens roles in config/idp.yaml; a user whose groups map to more than one role is
         refused (segregation of duties), as is a user with no mapped group.

Production refuses to start without a strong IPOLENS_SECRET (>= 32 characters, not the
.env.example placeholder).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass

from ..core.config import CONFIG_DIR, load_yaml

ENV = os.environ.get("IPOLENS_ENV", "development")
AUTH_MODE = os.environ.get("IPOLENS_AUTH", "token").strip().lower()
PLACEHOLDER_SECRETS = {"change-me-to-64-random-hex-chars", "change-me", "changeme", "secret", "test-secret"}
MIN_SECRET_LEN = 32


class ConfigError(RuntimeError):
    pass


def check_secret(env: str, secret: str | None) -> None:
    """Production must have a strong, explicitly configured signing secret."""
    if env != "production":
        return
    if not secret:
        raise ConfigError("IPOLENS_SECRET is required when IPOLENS_ENV=production")
    if secret.strip().lower() in PLACEHOLDER_SECRETS:
        raise ConfigError("IPOLENS_SECRET is still the .env.example placeholder; generate one (python -c \"import secrets;print(secrets.token_hex(32))\")")
    if len(secret) < MIN_SECRET_LEN:
        raise ConfigError(f"IPOLENS_SECRET must be at least {MIN_SECRET_LEN} characters in production")


if AUTH_MODE not in ("token", "proxy"):
    raise ConfigError(f"IPOLENS_AUTH must be 'token' or 'proxy', not '{AUTH_MODE}'")
check_secret(ENV, os.environ.get("IPOLENS_SECRET"))
_SECRET = os.environ.get("IPOLENS_SECRET") or secrets.token_hex(32)
TOKEN_TTL = int(os.environ.get("IPOLENS_TOKEN_TTL", "28800"))
SEC = load_yaml(CONFIG_DIR / "security.yaml")
LEVELS = load_yaml(CONFIG_DIR / "sources.yaml")["confidentiality_levels"]


@dataclass(frozen=True)
class User:
    username: str
    name: str
    role: str

    @property
    def permissions(self) -> set[str]:
        return set(SEC["roles"][self.role]["permissions"])

    @property
    def clearance(self) -> str:
        return SEC["roles"][self.role]["clearance"]

    def can(self, perm: str) -> bool:
        return perm in self.permissions

    def cleared_for(self, level: str) -> bool:
        return LEVELS.index(self.clearance) >= LEVELS.index(level or "public")


def _pbkdf2(pw: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)


_USERS: dict[str, dict] = {}
if ENV != "production" and AUTH_MODE == "token":
    for u in SEC.get("demo_users", []):
        salt = secrets.token_bytes(16)
        _USERS[u["username"]] = {"name": u["name"], "role": u["role"], "salt": salt, "hash": _pbkdf2(u["password"], salt)}
_DUMMY_SALT = secrets.token_bytes(16)
_DUMMY_HASH = _pbkdf2(secrets.token_hex(8), _DUMMY_SALT)


def authenticate(username: str, password: str) -> User | None:
    u = _USERS.get(username)
    if not u:                                   # same work for unknown users: no timing oracle on usernames
        hmac.compare_digest(_DUMMY_HASH, _pbkdf2(password, _DUMMY_SALT))
        return None
    if not hmac.compare_digest(u["hash"], _pbkdf2(password, u["salt"])):
        return None
    return User(username, u["name"], u["role"])


def issue_token(user: User) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"sub": user.username, "name": user.name, "role": user.role,
                                                "exp": int(time.time()) + TOKEN_TTL}).encode()).decode().rstrip("=")
    sig = hmac.new(_SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def verify_token(token: str) -> User | None:
    try:
        body, sig = token.rsplit(".", 1)
    except ValueError:
        return None
    if not hmac.compare_digest(sig, hmac.new(_SECRET.encode(), body.encode(), hashlib.sha256).hexdigest()):
        return None
    try:
        data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except ValueError:
        return None
    if data.get("exp", 0) < time.time() or data.get("role") not in SEC["roles"]:
        return None
    return User(data["sub"], data["name"], data["role"])


def demo_user_list() -> list[dict]:
    if ENV == "production" or AUTH_MODE != "token":
        return []
    return [{"username": u["username"], "name": u["name"], "role": u["role"], "password": u["password"]} for u in SEC.get("demo_users", [])]


# ---------------------------------------------------------------------------- login throttling
class LoginThrottle:
    """At most `limit` failed logins per username per `window` seconds; then 429 until the oldest
    failure ages out. Per process: behind several replicas the bank's IdP/WAF lockout is the
    authoritative control (in production, proxy mode has no local passwords at all)."""

    def __init__(self, limit: int = 5, window: float = 300.0):
        self.limit, self.window = limit, window
        self._fails: dict[str, deque] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque:
        q = self._fails.setdefault(key, deque())
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def retry_after(self, username: str) -> int:
        """Seconds until another attempt is allowed (0 = allowed now)."""
        key, now = username.strip().lower(), time.time()
        with self._lock:
            q = self._prune(key, now)
            if len(q) < self.limit:
                if not q:
                    self._fails.pop(key, None)
                return 0
            return max(1, int(self.window - (now - q[0])) + 1)

    def failed(self, username: str) -> int:
        key, now = username.strip().lower(), time.time()
        with self._lock:
            q = self._prune(key, now)
            q.append(now)
            if len(self._fails) > 10_000:           # bound memory under a username-spraying attack
                for k in [k for k, v in self._fails.items() if not v or now - v[-1] > self.window]:
                    self._fails.pop(k, None)
            return len(q)

    def succeeded(self, username: str) -> None:
        with self._lock:
            self._fails.pop(username.strip().lower(), None)

    def reset(self) -> None:
        with self._lock:
            self._fails.clear()


THROTTLE = LoginThrottle(int(os.environ.get("IPOLENS_LOGIN_MAX_FAILURES", "5")), float(os.environ.get("IPOLENS_LOGIN_WINDOW_S", "300")))


# ---------------------------------------------------------------------------- proxy (IdP) mode
def _load_idp() -> dict:
    p = CONFIG_DIR / "idp.yaml"
    return load_yaml(p) if p.exists() else {}


IDP = _load_idp()


def _trusted_networks() -> list:
    raw = os.environ.get("IPOLENS_TRUSTED_PROXIES", "")
    nets = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if part:
            nets.append(ipaddress.ip_network(part, strict=False))
    return nets


TRUSTED = _trusted_networks()
if AUTH_MODE == "proxy" and not TRUSTED:
    raise ConfigError("IPOLENS_AUTH=proxy needs IPOLENS_TRUSTED_PROXIES (CIDRs of the authenticating proxy)")


def is_trusted_proxy(host: str | None) -> bool:
    if not host:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(ip in n for n in TRUSTED)


def role_for_groups(groups: list[str], idp: dict | None = None) -> str | None:
    """Map IdP groups to exactly one IPOLens role. Two different roles = refused (SoD)."""
    idp = IDP if idp is None else idp
    mapping = {str(k).strip().lower(): v for k, v in (idp.get("group_roles") or {}).items()}
    roles = {mapping[g.strip().lower()] for g in groups if g.strip().lower() in mapping}
    roles = {r for r in roles if r in SEC["roles"]}
    if len(roles) != 1:
        return None
    return roles.pop()


def proxy_user(client_host: str | None, headers) -> tuple[User | None, str]:
    """Returns (user, reason). Headers are ignored unless the peer is a trusted proxy."""
    if not is_trusted_proxy(client_host):
        return None, "identity headers are accepted only from the trusted proxy"
    h = IDP.get("headers") or {}
    username = (headers.get(h.get("user", "X-Forwarded-User")) or "").strip()
    if not username:
        return None, "no authenticated user from the identity provider"
    sep = h.get("groups_separator", ",")
    raw_groups = headers.get(h.get("groups", "X-Forwarded-Groups")) or ""
    groups = [g for g in raw_groups.split(sep) if g.strip()]
    role = role_for_groups(groups)
    if not role:
        return None, "your identity-provider groups map to no single IPOLens role"
    name = (headers.get(h.get("name", "X-Forwarded-Preferred-Username")) or username).strip()
    return User(username[:80], name[:120], role), ""
