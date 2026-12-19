"""Governance over the real HTTP API with a throwaway database: roles, reasons, maker-checker,
fingerprinted approvals, append-only storage and tamper-evident audit."""
import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    d = tmp_path_factory.mktemp("db")
    from ipolens.api import app as appmod
    from ipolens.service import Service
    from ipolens.store.db import Store
    appmod.SVC = Service(Store(f"sqlite:///{(d / 't.db').as_posix()}"))
    return TestClient(appmod.app)


def H(client, user):
    r = client.post("/api/auth/login", json={"username": user, "password": "demo-" + user})
    assert r.status_code == 200
    return {"Authorization": "Bearer " + r.json()["token"]}


@pytest.fixture(scope="module")
def ready(client):
    A = H(client, "analyst")
    job = client.post("/api/cases/tonbo-2026/runs", json={"mode": "pattern"}, headers=A).json()["job_id"]
    for _ in range(120):
        j = client.get(f"/api/jobs/{job}", headers=A).json()
        if j["status"] in ("done", "error"):
            break
        time.sleep(0.25)
    assert j["status"] == "done", j
    return A


def dec(client, h, xid, action, reason="Checked against the RHP page", **kw):
    return client.post("/api/cases/tonbo-2026/decisions", json={"exception_id": xid, "action": action, "reason": reason, **kw}, headers=h)


def test_auth_required(client):
    assert client.get("/api/cases").status_code == 401
    assert client.get("/api/cases", headers={"Authorization": "Bearer forged.token"}).status_code == 401
    assert client.post("/api/auth/login", json={"username": "analyst", "password": "wrong"}).status_code == 401


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["x-frame-options"] == "DENY" and "default-src 'self'" in r.headers["content-security-policy"]


def test_reason_and_role_rules(client, ready):
    A, R, P = ready, H(client, "reviewer"), H(client, "approver")
    assert dec(client, A, "CNF-ISSUE_SIZE", "choose", reason="ok", candidate=0).status_code == 422
    assert dec(client, A, "POL-PROFIT_3Y", "set_outcome", value="pass").status_code == 403
    assert dec(client, P, "CNF-ISSUE_SIZE", "choose", candidate=0).status_code == 403          # approver cannot resolve
    assert dec(client, A, "CNF-ISSUE_SIZE", "acknowledge").status_code == 422                 # conflicts must be chosen
    assert dec(client, A, "SNP-price_band_high", "update_snapshot").status_code == 422        # no such open exception
    assert client.post("/api/cases/tonbo-2026/runs", json={"mode": "gold"}, headers=P).status_code == 403


def test_timestamp_precision_can_be_acknowledged_with_reason(client, ready):
    assert dec(client, ready, "SNP-TIMESTAMP", "acknowledge", reason="short").status_code == 422
    r = dec(client, ready, "SNP-TIMESTAMP", "acknowledge", reason="times were not captured in the PoC snapshot run")
    assert r.status_code == 200


def test_full_cycle_with_maker_checker(client, ready):
    A, R, P = ready, H(client, "reviewer"), H(client, "approver")
    assert dec(client, A, "CNF-ISSUE_SIZE", "choose", candidate=0, reason="RHP tier 1; gap is the employee discount").status_code == 200
    assert dec(client, A, "OCR", "acknowledge", reason="image-only pages are not cited by any field").status_code == 200
    assert dec(client, A, "POL-GROUP_CAP", "supply_input", value={"existing_group_exposure_cr": "-5"}).status_code == 422
    assert dec(client, A, "POL-GROUP_CAP", "supply_input", value={"existing_group_exposure_cr": "18.5"}).status_code == 200
    for x, a, b in (("LIM-LIM_ISSUER", "issuer_limit_cr", "issuer_exposure_cr"), ("LIM-LIM_ANNUAL", "annual_ipo_limit_cr", "annual_ipo_used_cr"), ("LIM-LIM_CME", "cme_limit_cr", "cme_used_cr")):
        assert dec(client, A, x, "supply_input", value={a: "100", b: "10"}).status_code == 200
    assert dec(client, R, "POL-PROFIT_3Y", "set_outcome", value="conditional", reason="stub loss noted for the IC").status_code == 200
    assert dec(client, R, "PVER", "acknowledge", reason="thresholds per problem statement; mapping pending").status_code == 200
    snap = client.get("/api/cases/tonbo-2026", headers=R).json()["snapshot"]
    assert snap["gate"]["state"] == "ready_for_recommendation"
    # stale fingerprint is refused
    sec = snap["note"]["sections"][0]
    assert client.post(f"/api/cases/tonbo-2026/sections/{sec['id']}/approve", json={"fingerprint": "deadbeef"}, headers=R).status_code == 422
    for s in snap["note"]["sections"]:
        if not s["human_only"]:
            assert client.post(f"/api/cases/tonbo-2026/sections/{s['id']}/approve", json={"fingerprint": s["fingerprint"]}, headers=R).status_code == 200
    snap = client.get("/api/cases/tonbo-2026", headers=P).json()["snapshot"]
    body = {"recommendation": "Subscribe within the holding cap, with stop-loss monitoring.", "note_fingerprint": snap["note_fingerprint"],
            "amount": snap["metrics"]["proposed_amount_cr"]["value"]}
    # maker-checker: a person who reviewed this cycle cannot approve, even holding the approver role
    from ipolens.api import app as appmod
    from ipolens.security.auth import User
    from ipolens.service import Forbidden
    with pytest.raises(Forbidden):
        appmod.SVC.final_approve(User("reviewer", "Rohan", "approver"), "tonbo-2026", body)
    assert client.post("/api/cases/tonbo-2026/approve", json={**body, "recommendation": "too short"}, headers=P).status_code == 422
    # the approved amount must be the amount the policy was tested at
    assert client.post("/api/cases/tonbo-2026/approve", json={**body, "amount": "30"}, headers=P).status_code == 422
    r = client.post("/api/cases/tonbo-2026/approve", json=body, headers=P)
    assert r.status_code == 200 and r.json()["state"] == "approved"


def test_exports_and_audit(client, ready):
    AU = H(client, "auditor")
    for k in ("working.xlsx", "icnote.docx", "icnote.pdf", "exceptions.csv", "audit.json", "lineage.json"):
        r = client.get(f"/api/cases/tonbo-2026/export/{k}", headers=AU)
        assert r.status_code == 200 and len(r.content) > 500, k
    v = client.get("/api/audit/verify", headers=AU).json()
    assert v["ok"] and v["events"] > 10


def test_append_only_and_tamper_evidence(client, ready):
    from ipolens.api import app as appmod
    st = appmod.SVC.store
    with pytest.raises(Exception):
        with st.engine.begin() as c:
            c.execute(text("UPDATE audit_events SET reason='edited' WHERE seq=1"))
    with pytest.raises(Exception):
        with st.engine.begin() as c:
            c.execute(text("DELETE FROM decisions"))
    # an attacker with DBA rights drops the trigger and edits a row: the hash chain exposes it
    with st.engine.begin() as c:
        c.execute(text("DROP TRIGGER audit_events_no_update"))
        c.execute(text("UPDATE audit_events SET reason='nothing to see' WHERE seq=3"))
    v = st.verify_chain()
    assert v["ok"] is False and v["broken_at_seq"] == 3


def test_excel_working_uses_named_live_formulas(client, ready):
    import io
    from openpyxl import load_workbook
    AU = H(client, "auditor")
    wb = load_workbook(io.BytesIO(client.get("/api/cases/tonbo-2026/export/working.xlsx", headers=AU).content))
    ws = wb["Calculations"]
    row = next(r for r in ws.iter_rows(min_row=2) if r[0].value == "issue_size_cr")
    assert row[2].value == "=offer_shares*price_band_high/CRORE"
    assert "offer_shares" in wb.defined_names and "mcap_cr" in wb.defined_names
