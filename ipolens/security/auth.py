"""Authentication and role-based access control.

Production: identities come from the bank's identity provider (OIDC / Azure AD / LDAP) through a
reverse proxy or an OIDC middleware; IPOLens consumes the role claim. This module provides the
same contract with signed bearer tokens and demo users, which are refused when IPOLENS_ENV=production.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass

from ..core.config import CONFIG_DIR, load_yaml

ENV = os.environ.get("IPOLENS_ENV", "development")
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
if ENV != "production":
    for u in SEC.get("demo_users", []):
        salt = secrets.token_bytes(16)
        _USERS[u["username"]] = {"name": u["name"], "role": u["role"], "salt": salt, "hash": _pbkdf2(u["password"], salt)}


def authenticate(username: str, password: str) -> User | None:
    u = _USERS.get(username)
    if not u or not hmac.compare_digest(u["hash"], _pbkdf2(password, u["salt"])):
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
    data = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    if data.get("exp", 0) < time.time() or data.get("role") not in SEC["roles"]:
        return None
    return User(data["sub"], data["name"], data["role"])


def demo_user_list() -> list[dict]:
    if ENV == "production":
        return []
    return [{"username": u["username"], "name": u["name"], "role": u["role"], "password": u["password"]} for u in SEC.get("demo_users", [])]
