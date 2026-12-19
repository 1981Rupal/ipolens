"""Fixer D · authentication: production secret policy, proxy (IdP) mode, group->role mapping, login throttling."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STRONG = "a" * 16 + "b" * 16 + "c" * 8


def _import_in_subprocess(module: str, **env) -> subprocess.CompletedProcess:
    e = {k: v for k, v in os.environ.items() if not k.startswith("IPOLENS_")}
    e.update(env)
    return subprocess.run([sys.executable, "-c", f"import {module}"], cwd=ROOT, env=e, capture_output=True, text=True, timeout=120)


# ---------------------------------------------------------------- production secret policy
def test_check_secret_rules():
    from ipolens.security.auth import ConfigError, check_secret
    check_secret("development", None)                      # dev: a random per-process secret is fine
    check_secret("production", STRONG)
    for bad in (None, "", "change-me-to-64-random-hex-chars", "short-secret"):
        with pytest.raises(ConfigError):
            check_secret("production", bad)


def test_production_refuses_to_start_without_a_strong_secret():
    r = _import_in_subprocess("ipolens.security.auth", IPOLENS_ENV="production")
    assert r.returncode != 0 and "IPOLENS_SECRET is required" in r.stderr
    r = _import_in_subprocess("ipolens.security.auth", IPOLENS_ENV="production", IPOLENS_SECRET="change-me-to-64-random-hex-chars")
    assert r.returncode != 0 and "placeholder" in r.stderr
    r = _import_in_subprocess("ipolens.security.auth", IPOLENS_ENV="production", IPOLENS_SECRET=STRONG)
    assert r.returncode == 0, r.stderr


def test_proxy_mode_needs_trusted_proxies():
    r = _import_in_subprocess("ipolens.security.auth", IPOLENS_AUTH="proxy")
    assert r.returncode != 0 and "IPOLENS_TRUSTED_PROXIES" in r.stderr
    r = _import_in_subprocess("ipolens.security.auth", IPOLENS_AUTH="proxy", IPOLENS_TRUSTED_PROXIES="10.0.0.0/8")
    assert r.returncode == 0, r.stderr


def test_production_has_no_demo_users_and_no_api_docs():
    code = ("from ipolens.security import auth; assert auth.demo_user_list() == [] and auth._USERS == {};"
            "from ipolens.api import app as m; assert m.app.docs_url is None and m.app.openapi_url is None and m.app.redoc_url is None;"
            "print('ok')")
    e = {k: v for k, v in os.environ.items() if not k.startswith("IPOLENS_")}
    e.update(IPOLENS_ENV="production", IPOLENS_SECRET=STRONG)
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=e, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and "ok" in r.stdout, r.stderr[-2000:]


# ---------------------------------------------------------------- tokens
def test_tampered_or_garbage_tokens_are_rejected():
    from ipolens.security.auth import User, issue_token, verify_token
    t = issue_token(User("analyst", "A", "analyst"))
    assert verify_token(t).role == "analyst"
    body, sig = t.rsplit(".", 1)
    assert verify_token(body + "." + "0" * len(sig)) is None
    assert verify_token("not-a-token") is None and verify_token("%%%." + sig) is None


# ---------------------------------------------------------------- proxy mode
IDP = {"group_roles": {"IPO-ANALYST": "analyst", "IPO-REVIEWER": "reviewer", "IPO-APPROVER": "approver"}}


def test_groups_map_to_exactly_one_role():
    from ipolens.security.auth import role_for_groups
    assert role_for_groups(["ipo-analyst"], IDP) == "analyst"                     # case-insensitive
    assert role_for_groups(["Staff", "IPO-REVIEWER"], IDP) == "reviewer"          # unmapped groups ignored
    assert role_for_groups(["IPO-ANALYST", "IPO-APPROVER"], IDP) is None          # maker + checker = refused
    assert role_for_groups(["Staff"], IDP) is None
    assert role_for_groups([], IDP) is None


def test_proxy_headers_trusted_only_from_the_proxy(monkeypatch):
    import ipaddress

    from ipolens.security import auth
    monkeypatch.setattr(auth, "TRUSTED", [ipaddress.ip_network("10.20.0.0/24")])
    monkeypatch.setattr(auth, "IDP", {**IDP, "headers": {"user": "X-Forwarded-User", "groups": "X-Forwarded-Groups"}})
    h = {"X-Forwarded-User": "asha", "X-Forwarded-Groups": "Staff,IPO-ANALYST"}
    u, _ = auth.proxy_user("10.20.0.7", h)
    assert u and u.username == "asha" and u.role == "analyst"
    u, why = auth.proxy_user("192.168.1.9", h)                                    # spoofed headers from a client
    assert u is None and "trusted proxy" in why
    assert auth.proxy_user(None, h)[0] is None and auth.proxy_user("not-an-ip", h)[0] is None
    assert auth.proxy_user("10.20.0.7", {"X-Forwarded-Groups": "IPO-ANALYST"})[0] is None   # no user
    assert auth.proxy_user("10.20.0.7", {"X-Forwarded-User": "x", "X-Forwarded-Groups": "IPO-ANALYST,IPO-APPROVER"})[0] is None


def test_idp_config_maps_only_to_known_roles():
    from ipolens.core.config import CONFIG_DIR, load_yaml
    from ipolens.security.auth import SEC
    idp = load_yaml(CONFIG_DIR / "idp.yaml")
    assert idp["headers"]["user"] and idp["group_roles"]
    unknown = {r for r in idp["group_roles"].values() if r not in SEC["roles"]}
    assert unknown <= {"viewer"}, unknown        # 'viewer' arrives with the governance fixer's security.yaml


# ---------------------------------------------------------------- login throttling
def test_throttle_locks_after_five_failures_and_ages_out(monkeypatch):
    from ipolens.security import auth
    t = auth.LoginThrottle(limit=5, window=300)
    now = [1000.0]
    monkeypatch.setattr(auth.time, "time", lambda: now[0])
    for _ in range(4):
        t.failed("Analyst")
    assert t.retry_after("analyst") == 0
    t.failed("analyst")
    assert t.retry_after("ANALYST") > 0                     # per username, case-insensitive
    assert t.retry_after("reviewer") == 0                   # other users unaffected
    now[0] += 301
    assert t.retry_after("analyst") == 0                    # window passed
    t.failed("analyst")
    t.succeeded("analyst")
    assert t.retry_after("analyst") == 0
