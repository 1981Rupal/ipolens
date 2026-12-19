"""Fixer D · API surface: health exposure, permissions, provider restriction, URL check, export 404,
login throttling over HTTP, upload off the event loop, proxy mode, comments and the new routes."""
import asyncio
import io
import time

import pytest
from fastapi.testclient import TestClient

CASE = "tonbo-2026"


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    d = tmp_path_factory.mktemp("d_api")
    from ipolens.api import app as appmod
    from ipolens.security.auth import THROTTLE
    from ipolens.service import Service
    from ipolens.store.db import Store
    THROTTLE.reset()
    appmod.SVC = Service(Store(f"sqlite:///{(d / 't.db').as_posix()}"))
    yield TestClient(appmod.app)
    THROTTLE.reset()


def H(client, user):
    r = client.post("/api/auth/login", json={"username": user, "password": "demo-" + user})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(scope="module")
def ready(client):
    A = H(client, "analyst")
    job = client.post(f"/api/cases/{CASE}/runs", json={"mode": "pattern"}, headers=A).json()["job_id"]
    for _ in range(240):
        j = client.get(f"/api/jobs/{job}", headers=A).json()
        if j["status"] in ("done", "error"):
            break
        time.sleep(0.25)
    assert j["status"] == "done", j
    return A


# ---------------------------------------------------------------- health
def test_health_is_minimal_before_sign_in_and_detailed_after(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}
    d = client.get("/api/health", headers=H(client, "auditor")).json()
    for k in ("env", "db", "ocr", "llm", "public_demo", "uploads", "auth"):
        assert k in d
    for k in ("configured", "name", "locality", "replay_available"):
        assert k in d["llm"]
    assert isinstance(d["llm"]["replay_available"], bool)


def test_demo_users_reports_auth_mode(client):
    d = client.get("/api/auth/demo-users").json()
    assert d["auth"] == "token" and d["users"]


# ---------------------------------------------------------------- declared permissions are enforced
def test_audit_verify_and_config_need_their_permissions(client):
    A, U = H(client, "analyst"), H(client, "auditor")
    assert client.get("/api/audit/verify", headers=A).status_code == 403
    assert client.get("/api/audit/verify", headers=U).status_code == 200          # auditor has audit.verify
    assert client.get(f"/api/config/{CASE}", headers=A).status_code == 403
    from ipolens.security.auth import User
    from ipolens.api import app as appmod
    admin = User("ops", "Ops", "admin")                                          # admin has config.read
    tok = {"Authorization": "Bearer " + appmod.issue_token(admin)}
    assert client.get(f"/api/config/{CASE}", headers=tok).status_code == 200


# ---------------------------------------------------------------- run provider restriction
def test_run_provider_limited_to_the_configured_one(client, monkeypatch):
    A = H(client, "analyst")
    monkeypatch.setenv("IPOLENS_LLM_PROVIDER", "ollama")
    r = client.post(f"/api/cases/{CASE}/runs", json={"mode": "pattern+llm", "provider": "gemini"}, headers=A)
    assert r.status_code == 422 and "not configured" in r.json()["detail"]
    from ipolens.api import app as appmod
    assert appmod.allowed_providers(CASE)[0] == "ollama"
    monkeypatch.setenv("IPOLENS_LLM_PROVIDER", "none")
    r = client.post(f"/api/cases/{CASE}/runs", json={"mode": "pattern+llm", "provider": "ollama"}, headers=A)
    assert r.status_code == 422


def test_replay_allowed_only_when_the_case_ships_a_recording(client, monkeypatch, tmp_path):
    from ipolens.api import app as appmod
    monkeypatch.setenv("IPOLENS_LLM_PROVIDER", "none")
    reg = appmod.svc().registry(CASE)
    has = (reg.case_dir / "llm_replay").is_dir()
    assert ("replay" in appmod.allowed_providers(CASE)) == has


# ---------------------------------------------------------------- decisions, exports
def test_snapshot_url_must_be_http(client, ready):
    for bad in ("javascript:alert(1)", "data:text/html,x", "file:///etc/passwd", "https://", "http://a b.com"):
        r = client.post(f"/api/cases/{CASE}/decisions", headers=ready,
                        json={"exception_id": "SNP-x", "action": "update_snapshot", "reason": "checked the NSE notice",
                              "value": {"value": "1", "source": "NSE", "url": bad, "retrieved_at": "2026-10-12T09:30:00+05:30"}})
        assert r.status_code == 422 and "http" in r.json()["detail"], (bad, r.text)
    from ipolens.api.app import safe_url
    assert safe_url("https://www.nseindia.com/market-data/issue-information?symbol=TONBO")


def test_unknown_export_is_404_not_500(client, ready):
    assert client.get(f"/api/cases/{CASE}/export/foo.exe", headers=ready).status_code == 404
    from ipolens.outputs.exports import KINDS
    for k in KINDS:
        r = client.get(f"/api/cases/{CASE}/export/{k}", headers=ready)
        assert r.status_code == 200, (k, r.text[:200])
        assert '"' not in r.headers["content-disposition"].split('filename="')[1].rstrip('"')


def test_audit_csv_export_has_meta_columns(client, ready):
    t = client.get(f"/api/cases/{CASE}/export/audit.csv", headers=ready).content.decode("utf-8-sig")
    header = t.splitlines()[0].split(",")
    for c in ("field", "source_file", "pdf_page", "rhp_page", "original_value", "revised_value", "exception_type", "prev_hash", "hash"):
        assert c in header


# ---------------------------------------------------------------- comments
def test_comments_round_trip_and_target_format(client, ready):
    r = client.post(f"/api/cases/{CASE}/comments", headers=ready, json={"target": "field:revenue_fy25", "text": "Check the restated note"})
    assert r.status_code == 200, r.text
    assert client.post(f"/api/cases/{CASE}/comments", headers=ready, json={"target": "<script>", "text": "x"}).status_code == 422
    got = client.get(f"/api/cases/{CASE}/comments", headers=ready).json()
    assert any(c["target"] == "field:revenue_fy25" and c["text"] == "Check the restated note" for c in got)
    assert set(got[0]) == {"target", "text", "actor", "role", "at"}
    assert client.get(f"/api/cases/{CASE}/comments").status_code == 401


# ---------------------------------------------------------------- new governance routes (need Fixer A's service methods)
def _has(name):
    from ipolens.service import Service
    return hasattr(Service, name)


@pytest.mark.skipif(not _has("challenge_field"), reason="needs Fixer A: Service.challenge_field")
def test_challenge_route(client, ready):
    R = H(client, "reviewer")
    snap = client.get(f"/api/cases/{CASE}", headers=R).json()["snapshot"]
    key = next(iter(snap["fields"]))
    r = client.post(f"/api/cases/{CASE}/fields/{key}/challenge", headers=R, json={"reason": "figure looks restated twice"})
    assert r.status_code == 200, r.text
    assert {"version", "summary"} <= set(r.json())
    snap = client.get(f"/api/cases/{CASE}", headers=R).json()["snapshot"]
    assert any(x["id"] == f"CHL-{key}" and x["state"] == "open" for x in snap["exceptions"])
    assert client.post(f"/api/cases/{CASE}/fields/{key}/challenge", headers=H(client, "auditor"),
                       json={"reason": "auditors do not challenge"}).status_code == 403


@pytest.mark.skipif(not _has("update_input"), reason="needs Fixer A: Service.update_input")
def test_update_input_route(client, ready):
    r = client.post(f"/api/cases/{CASE}/inputs", headers=ready, json={"key": "proposed_bid_cr", "value": "20", "reason": "IC asked for a smaller bid"})
    assert r.status_code == 200, r.text
    assert {"version", "summary"} <= set(r.json())
    assert client.post(f"/api/cases/{CASE}/inputs", headers=H(client, "auditor"),
                       json={"key": "proposed_bid_cr", "value": "20", "reason": "not my job at all"}).status_code == 403


def test_final_approval_body_accepts_deviation_ref():
    from ipolens.api.app import FinalApproval
    b = FinalApproval(recommendation="x" * 25, note_fingerprint="f", deviation_ref="DEV-2026-114")
    assert b.model_dump()["deviation_ref"] == "DEV-2026-114"


# ---------------------------------------------------------------- upload runs off the event loop
def test_upload_parsing_runs_in_the_threadpool(client, monkeypatch):
    from ipolens.api import app as appmod
    seen = {}

    def fake(user, data, name, issuer, board, exchanges):
        try:
            asyncio.get_running_loop()
            seen["on_loop"] = True
        except RuntimeError:
            seen["on_loop"] = False
        seen["name"] = name
        return {"case_id": "x", "existing": True}

    monkeypatch.setenv("IPOLENS_ALLOW_UPLOAD", "1")
    monkeypatch.setattr(appmod.svc(), "create_from_upload", fake)
    r = client.post("/api/cases", headers=H(client, "analyst"), files={"file": ("../../evil name.pdf", io.BytesIO(b"%PDF-1.7\n"), "application/pdf")})
    assert r.status_code == 200, r.text
    assert seen["on_loop"] is False and "/" not in seen["name"]
    r = client.post("/api/cases", headers=H(client, "auditor"), files={"file": ("a.pdf", io.BytesIO(b"%PDF-1.7\n"), "application/pdf")})
    assert r.status_code == 403


# ---------------------------------------------------------------- login throttling over HTTP (run last: it locks 'reviewer')
def test_login_throttled_after_five_failures(client):
    from ipolens.security.auth import THROTTLE
    THROTTLE.reset()
    for _ in range(5):
        assert client.post("/api/auth/login", json={"username": "reviewer", "password": "nope"}).status_code == 401
    r = client.post("/api/auth/login", json={"username": "reviewer", "password": "demo-reviewer"})
    assert r.status_code == 429 and int(r.headers["retry-after"]) > 0                     # even the right password waits
    assert client.post("/api/auth/login", json={"username": "approver", "password": "demo-approver"}).status_code == 200
    assert client.post("/api/auth/login", json={"username": "x" * 81, "password": "y"}).status_code == 422
    THROTTLE.reset()


# ---------------------------------------------------------------- proxy mode over HTTP
def test_proxy_mode_end_to_end(client, monkeypatch):
    import ipaddress

    from ipolens.api import app as appmod
    from ipolens.security import auth
    monkeypatch.setattr(appmod, "AUTH_MODE", "proxy")
    monkeypatch.setattr(auth, "TRUSTED", [ipaddress.ip_network("10.20.0.0/24")])
    monkeypatch.setattr(auth, "IDP", {"group_roles": {"IPO-ANALYST": "analyst", "IPO-APPROVER": "approver"}})
    hdr = {"X-Forwarded-User": "asha", "X-Forwarded-Groups": "IPO-ANALYST"}
    via_proxy = TestClient(appmod.app, client=("10.20.0.5", 4000))
    direct = TestClient(appmod.app, client=("203.0.113.9", 4000))
    me = via_proxy.get("/api/me", headers=hdr)
    assert me.status_code == 200 and me.json()["role"] == "analyst"
    assert direct.get("/api/me", headers=hdr).status_code == 401                           # spoofed headers ignored
    assert via_proxy.get("/api/me", headers={**hdr, "X-Forwarded-Groups": "IPO-ANALYST,IPO-APPROVER"}).status_code == 401
    assert via_proxy.post("/api/auth/login", json={"username": "analyst", "password": "demo-analyst"}).status_code == 404
