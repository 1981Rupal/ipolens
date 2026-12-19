"""Fixer A · governance: breaches as their own items, segregation of duties, structured audit meta,
reviewer challenges, bank inputs, approval bound to the tested amount, production policy gate,
masking by lineage, required market inputs and job-failure logging.

Every test starts a fresh review cycle (a new extraction): decisions belong to an extraction, so the
cycles are independent while the expensive document ingestion is shared."""
import dataclasses
import logging
import uuid

import pytest

from ipolens.pipeline import compute
from ipolens.security.auth import User
from ipolens.service import Forbidden, Invalid, Service
from ipolens.store import db as S
from ipolens.store.db import Store

CASE = "tonbo-2026"
ANALYST = User("analyst", "Asha", "analyst")
REVIEWER = User("reviewer", "Rohan", "reviewer")
REVIEWER2 = User("reviewer2", "Second reviewer", "reviewer")
APPROVER = User("approver", "Meera", "approver")
OBSERVER = User("observer", "Credit risk observer", "viewer")
V1_IDS = {"CNF-ISSUE_SIZE", "LIM-LIM_ANNUAL", "LIM-LIM_CME", "LIM-LIM_ISSUER", "POL-GROUP_CAP", "POL-PROFIT_3Y", "PVER", "SNP-TIMESTAMP", "OCR"}
WHY = "checked against the source document"


@pytest.fixture(scope="module")
def svc(tmp_path_factory):
    d = tmp_path_factory.mktemp("a_db")
    return Service(Store(f"sqlite:///{(d / 'a.db').as_posix()}"))


def fresh(svc) -> dict:
    """A new extraction = a new, clean review cycle on the reference case."""
    jid = uuid.uuid4().hex[:12]
    svc.store.insert(S.jobs, id=jid, case_id=CASE, kind="extract:pattern", status="queued", progress=0, message="t",
                     created_at="2026-12-19T00:00:00+00:00", created_by=ANALYST.username)
    svc._run_extraction(jid, CASE, "pattern", None, ANALYST)
    assert svc.job(jid)["status"] == "done", svc.job(jid)
    return svc.latest(CASE, ANALYST)


def x_of(snap, xid):
    return next((x for x in snap["exceptions"] if x["id"] == xid), None)


def settle(svc, *, group="18.5", annual=("100", "10")):
    """Resolve the v1 data items as the analyst and the judgements as the reviewer."""
    svc.decide(ANALYST, CASE, {"exception_id": "CNF-ISSUE_SIZE", "action": "choose", "candidate": 0, "reason": "RHP tier 1; gap is the employee discount"})
    svc.decide(ANALYST, CASE, {"exception_id": "OCR", "action": "acknowledge", "reason": "image-only pages are not cited"})
    svc.decide(ANALYST, CASE, {"exception_id": "SNP-TIMESTAMP", "action": "acknowledge", "reason": "times not captured in the snapshot run"})
    svc.decide(ANALYST, CASE, {"exception_id": "POL-GROUP_CAP", "action": "supply_input", "value": {"existing_group_exposure_cr": group}, "reason": WHY})
    for xid, a, b, va, vb in (("LIM-LIM_ISSUER", "issuer_limit_cr", "issuer_exposure_cr", "100", "10"),
                              ("LIM-LIM_ANNUAL", "annual_ipo_limit_cr", "annual_ipo_used_cr", *annual),
                              ("LIM-LIM_CME", "cme_limit_cr", "cme_used_cr", "1000", "100")):
        svc.decide(ANALYST, CASE, {"exception_id": xid, "action": "supply_input", "value": {a: va, b: vb}, "reason": WHY})
    svc.decide(REVIEWER, CASE, {"exception_id": "POL-PROFIT_3Y", "action": "set_outcome", "value": "conditional", "reason": "stub loss noted for the IC"})
    return svc.decide(REVIEWER, CASE, {"exception_id": "PVER", "action": "acknowledge", "reason": "thresholds per problem statement"})


def approve_sections(svc, user=REVIEWER):
    snap = svc.latest(CASE, user)
    for s in snap["note"]["sections"]:
        if not s["human_only"]:
            snap = svc.approve_section(user, CASE, s["id"], s["fingerprint"])
    return snap


# ---------------------------------------------------------------------------- invariants
def test_fresh_v1_has_the_nine_exceptions_with_requires(svc):
    snap = fresh(svc)
    assert {x["id"] for x in snap["exceptions"]} == V1_IDS
    assert all(x["state"] == "open" for x in snap["exceptions"])
    assert snap["gate"]["state"] == "withheld"
    req = {x["id"]: x["requires"] for x in snap["exceptions"]}
    assert req["POL-PROFIT_3Y"] == "judgement.record" and req["PVER"] == "judgement.record"
    assert req["CNF-ISSUE_SIZE"] == "exception.resolve" and req["LIM-LIM_ANNUAL"] == "exception.resolve"


# ---------------------------------------------------------------------------- C1 · breaches are their own items
def test_breach_is_not_resolved_by_the_input_that_caused_it(svc):
    fresh(svc)
    snap = settle(svc, group="40", annual=("200", "180"))       # ₹40 + ₹25 Cr > ₹50 Cr cap; ₹180 + ₹25 Cr > ₹200 Cr limit
    for br, pend in (("BR-GROUP_CAP", "POL-GROUP_CAP"), ("BR-LIM_ANNUAL", "LIM-LIM_ANNUAL")):
        b = x_of(snap, br)
        assert b and b["type"] == "policy_breach" and b["state"] == "open" and b["requires"] == "breach.acknowledge", b
        assert x_of(snap, pend)["state"] == "resolved" and x_of(snap, pend)["type"] in ("policy_pending", "limit_pending")
    assert snap["gate"]["state"] == "withheld"                      # an unacknowledged breach blocks the conclusion
    with pytest.raises(Forbidden):
        svc.decide(ANALYST, CASE, {"exception_id": "BR-GROUP_CAP", "action": "acknowledge", "reason": "the analyst cannot do this"})
    svc.decide(REVIEWER, CASE, {"exception_id": "BR-GROUP_CAP", "action": "acknowledge", "reason": "deviation to be approved by ALCO"})
    snap = svc.decide(APPROVER, CASE, {"exception_id": "BR-LIM_ANNUAL", "action": "acknowledge", "reason": "deviation to be approved by ALCO"})
    assert x_of(snap, "BR-GROUP_CAP")["resolution"]["actor"] == "reviewer"
    assert snap["gate"]["state"] == "ready_with_breaches"
    assert {"GROUP_CAP", "LIM_ANNUAL"} <= set(snap["gate"]["breaches"])


def test_resolution_applies_only_to_the_same_exception_type():
    from ipolens.review.exceptions import _resolution_for
    breach = {"id": "BR-X", "type": "policy_breach"}
    assert _resolution_for(breach, {"action": "supply_input", "exception": {"type": "limit_pending"}}) is None
    assert _resolution_for(breach, {"action": "acknowledge", "exception": {"type": "policy_breach"}})
    assert _resolution_for({"id": "CHL-a", "type": "reviewer_challenge"}, {"action": "challenge", "exception": {"type": "reviewer_challenge"}}) is None


# ---------------------------------------------------------------------------- C2 · segregation of duties
def test_section_approval_segregation(svc):
    fresh(svc)
    settle(svc)
    snap = svc.latest(CASE, REVIEWER)
    sec = next(s for s in snap["note"]["sections"] if not s["human_only"])
    with pytest.raises(Forbidden):                                   # the analyst has no section.approve any more
        svc.approve_section(ANALYST, CASE, sec["id"], sec["fingerprint"])
    # a reviewer who resolved a data exception in this cycle is a maker
    fresh(svc)
    svc.decide(REVIEWER2, CASE, {"exception_id": "OCR", "action": "acknowledge", "reason": "image-only pages are not cited"})
    snap = svc.latest(CASE, REVIEWER2)
    sec = next(s for s in snap["note"]["sections"] if not s["human_only"])
    with pytest.raises(Forbidden, match="maker-checker: you prepared or resolved items in this cycle"):
        svc.approve_section(REVIEWER2, CASE, sec["id"], sec["fingerprint"])
    # the analyst who ran the extraction is a maker too, whatever role they later hold
    with pytest.raises(Forbidden, match="maker-checker"):
        svc.approve_section(User("analyst", "Asha", "reviewer"), CASE, sec["id"], sec["fingerprint"])
    # a reviewer who only recorded judgements may approve
    svc.decide(REVIEWER, CASE, {"exception_id": "POL-PROFIT_3Y", "action": "set_outcome", "value": "conditional", "reason": "stub loss noted for the IC"})
    snap = svc.latest(CASE, REVIEWER)
    sec = next(s for s in snap["note"]["sections"] if not s["human_only"])
    svc.approve_section(REVIEWER, CASE, sec["id"], sec["fingerprint"])


# ---------------------------------------------------------------------------- C6 · audit meta
def test_decisions_write_source_page_and_original_value(svc):
    fresh(svc)
    svc.decide(ANALYST, CASE, {"exception_id": "CNF-ISSUE_SIZE", "action": "choose", "candidate": 0, "reason": "RHP tier 1; gap is the employee discount"})
    svc.decide(ANALYST, CASE, {"exception_id": "POL-GROUP_CAP", "action": "supply_input", "value": {"existing_group_exposure_cr": "18.5"}, "reason": WHY})
    evs = svc.store.audit_events(CASE)
    ch = [e for e in evs if e["action"] == "exception_choose"][-1]
    if "meta" not in ch:
        pytest.skip("Store without the meta column (owner B)")
    m = ch["meta"] if isinstance(ch["meta"], dict) else __import__("json").loads(ch["meta"])
    assert m["exception_type"] == "source_conflict" and m["revised_value"] == "852.18"
    assert "852.18" in m["original_value"] and "852.09" in m["original_value"]
    assert m["source_file"] == "rhp.pdf" and m["pdf_page"] == 111 and str(m["rhp_page"]) == "106"
    assert ch["before"] != "open"                                     # the original value, not the exception state
    si = [e for e in evs if e["action"] == "exception_supply_input"][-1]
    m2 = si["meta"] if isinstance(si["meta"], dict) else __import__("json").loads(si["meta"])
    assert m2["field"] == "existing_group_exposure_cr" and m2["revised_value"] == {"existing_group_exposure_cr": "18.5"}


# ---------------------------------------------------------------------------- C7 · challenge a verified field
def test_reviewer_can_challenge_a_verified_field(svc):
    fresh(svc)
    with pytest.raises(Forbidden):
        svc.challenge_field(ANALYST, CASE, "revenue_FY26", "analysts do not challenge their own work")
    with pytest.raises(Invalid):
        svc.challenge_field(REVIEWER, CASE, "no_such_field", "this field does not exist at all")
    with pytest.raises(Invalid):
        svc.challenge_field(REVIEWER, CASE, "revenue_FY26", "short")
    r = svc.challenge_field(REVIEWER, CASE, "revenue_FY26", "restated figure differs from the MD&A table")
    snap = svc.latest(CASE, ANALYST)
    x = x_of(snap, "CHL-revenue_FY26")
    assert x and x["state"] == "open" and x["severity"] == "high" and x["type"] == "reviewer_challenge"
    assert x["actions"] == ["correct", "accept"] and x["requires"] == "exception.resolve"
    assert r["summary"]["conclusion"] == "withheld"
    with pytest.raises(Invalid):
        svc.challenge_field(REVIEWER, CASE, "revenue_FY26", "challenging the same field twice")
    snap = svc.decide(ANALYST, CASE, {"exception_id": "CHL-revenue_FY26", "action": "correct", "value": "3626.50", "pdf_page": 94,
                                      "reason": "re-read the restated summary table"})
    f = snap["fields"]["revenue_FY26"]
    assert f["status"] == "corrected" and float(f["value"]) == 3626.5 and float(f["original"]["value"]) == 3626.48
    assert x_of(snap, "CHL-revenue_FY26")["state"] == "resolved"
    ev = [e for e in svc.store.audit_events(CASE) if e["action"] == "field_challenged"][-1]
    assert ev["target"] == "CHL-revenue_FY26" and ev["actor"] == "reviewer"


# ---------------------------------------------------------------------------- P1 · bank inputs and the approved amount
def test_update_input_and_final_approval_rules(svc):
    fresh(svc)
    with pytest.raises(Forbidden):
        svc.update_input(REVIEWER, CASE, "proposed_bid_cr", "30", "reviewers do not set the bid")
    with pytest.raises(Invalid):
        svc.update_input(ANALYST, CASE, "not_an_input", "30", "unknown keys are refused")
    with pytest.raises(Invalid):
        svc.update_input(ANALYST, CASE, "proposed_bid_cr", "-1", "negative amounts are refused")
    r = svc.update_input(ANALYST, CASE, "proposed_bid_cr", "30", "desk proposal raised to 30 Cr")
    snap = svc.latest(CASE, ANALYST)
    assert snap["inputs"]["proposed_bid_cr"]["value"] == "30" and r["version"] == snap["version"]
    tested = snap["metrics"]["proposed_amount_cr"]["value"]
    assert 29.99 < float(tested) <= 30
    settle(svc, annual=("200", "180"))                                  # 180 + 30 > 200: a limit breach
    svc.decide(REVIEWER, CASE, {"exception_id": "BR-LIM_ANNUAL", "action": "acknowledge", "reason": "deviation to be approved by ALCO"})
    snap = approve_sections(svc)
    assert snap["gate"]["state"] == "ready_with_breaches"
    body = {"recommendation": "Subscribe within the holding cap, with stop-loss monitoring.", "note_fingerprint": snap["note_fingerprint"],
            "amount": "25"}
    with pytest.raises(Invalid, match="policy was tested at ₹30.00 Cr"):
        svc.final_approve(APPROVER, CASE, body)
    body["amount"] = tested
    with pytest.raises(Invalid, match="deviation"):
        svc.final_approve(APPROVER, CASE, body)
    out = svc.final_approve(APPROVER, CASE, {**body, "deviation_ref": "ALCO/2026/117"})
    assert out["approval"]["valid"] and out["approval"]["value"]["deviation_ref"] == "ALCO/2026/117"
    assert out["approval"]["value"]["amount"] == str(tested) and "LIM_ANNUAL" in out["approval"]["value"]["breaches"]


def test_approver_acknowledging_a_breach_can_still_approve(svc):
    snap = svc.latest(CASE, APPROVER)
    assert snap["summary"]["case_state"] == "approved"                  # from the previous cycle: reviewer acknowledged
    fresh(svc)
    settle(svc, annual=("200", "180"))
    svc.decide(APPROVER, CASE, {"exception_id": "BR-LIM_ANNUAL", "action": "acknowledge", "reason": "deviation to be approved by ALCO"})
    snap = approve_sections(svc)
    out = svc.final_approve(APPROVER, CASE, {"recommendation": "Subscribe at the tested amount; deviation approved.", "amount": snap["metrics"]["proposed_amount_cr"]["value"],
                                             "note_fingerprint": snap["note_fingerprint"], "deviation_ref": "ALCO/2026/118"})
    assert out["summary"]["case_state"] == "approved"


# ---------------------------------------------------------------------------- C12 · production policy gate
def test_policy_version_cannot_be_acknowledged_in_production(svc, monkeypatch):
    fresh(svc)
    import ipolens.service as service
    monkeypatch.setattr(service, "ENV", "production")
    with pytest.raises(Invalid, match="approve the policy version in config first"):
        svc.decide(REVIEWER, CASE, {"exception_id": "PVER", "action": "acknowledge", "reason": "thresholds per problem statement"})
    with pytest.raises(Forbidden):                                      # and in any environment it is a reviewer's judgement
        monkeypatch.setattr(service, "ENV", "development")
        svc.decide(ANALYST, CASE, {"exception_id": "PVER", "action": "acknowledge", "reason": "thresholds per problem statement"})


# ---------------------------------------------------------------------------- S5 · masking by lineage
def test_observer_sees_bank_position_masked_by_lineage(svc):
    fresh(svc)
    settle(svc, group="18.5")
    full, masked = svc.latest(CASE, REVIEWER), svc.latest(CASE, OBSERVER)
    assert not full.get("masked") and masked["masked"] is True
    assert masked["inputs"]["existing_group_exposure_cr"]["value"] == "■■■"
    for mid in ("proposed_amount_cr", "proposed_shares", "max_bid_cr", "proposed_holding_pct", "stop_loss_price"):
        assert masked["metrics"][mid]["value"] == "■■■", mid
    assert masked["metrics"]["mcap_cr"]["value"] == full["metrics"]["mcap_cr"]["value"]     # public-derived values stay visible
    rules = {r["id"]: r for r in masked["policy"]["rules"]}
    assert rules["HOLDING_1PCT"]["actual"] == "■■■" and rules["GROUP_CAP"]["actual"] == "■■■"
    assert rules["MCAP"]["actual"] == {r["id"]: r for r in full["policy"]["rules"]}["MCAP"]["actual"]
    assert all(l["headroom"] == "■■■" and l["limit"] == "■■■" for l in masked["policy"]["limits"])
    assert x_of(masked, "POL-GROUP_CAP")["resolution"]["value"] == "■■■"
    comp = next(s for s in masked["note"]["sections"] if s["id"] == "compliance")
    assert all(l["text"] == "■■■" for l in comp["lines"] if any(r.get("key") == "proposed_amount_cr" for r in l.get("refs", [])))
    lim_table = next(t for t in comp["tables"] if t["title"].startswith("Limits"))
    assert all(row[1] == "■■■" for row in lim_table["rows"])
    # fingerprints are untouched, so nobody's approval depends on what they were allowed to see
    assert [s["fingerprint"] for s in masked["note"]["sections"]] == [s["fingerprint"] for s in full["note"]["sections"]]
    evs = svc.audit_events(CASE, OBSERVER)
    si = [e for e in evs if e["action"] == "exception_supply_input"]
    assert si and all(e["after"] == "■■■" and e.get("masked") for e in si)
    assert any(e["after"] not in ("", "■■■") for e in svc.audit_events(CASE, REVIEWER) if e["action"] == "exception_supply_input")


def test_observer_role_and_permissions():
    from ipolens.security.auth import SEC, authenticate
    assert SEC["roles"]["viewer"]["clearance"] == "internal"
    assert set(SEC["roles"]["viewer"]["permissions"]) == {"case.read", "export.download"}
    u = authenticate("observer", "demo-observer")
    assert u and u.role == "viewer" and not u.can("exception.resolve")
    assert "section.approve" not in SEC["roles"]["analyst"]["permissions"] and "input.edit" in SEC["roles"]["analyst"]["permissions"]
    rv = set(SEC["roles"]["reviewer"]["permissions"])
    assert {"judgement.record", "breach.acknowledge", "field.challenge", "section.approve"} <= rv
    assert "breach.acknowledge" in SEC["roles"]["approver"]["permissions"]


# ---------------------------------------------------------------------------- P4 · required market inputs, blocked calculations
def test_missing_market_input_blocks_with_roots_and_can_be_entered(svc):
    reg = svc.registry(CASE)
    cat = reg.sources["snapshot_catalogue"]
    assert all(cat[k]["required"] for k in ("anchor_shares", "anchor_amount_cr", "employee_discount"))
    reg2 = dataclasses.replace(reg, snapshots=[s for s in reg.snapshots if s["key"] != "anchor_amount_cr"])
    ex = svc._current_extraction(CASE)
    snap = compute(reg2, svc.doc(CASE), ex["artifact"], [])
    assert x_of(snap, "SNP-anchor_amount_cr")["type"] == "missing_snapshot"
    blocked = [x for x in snap["exceptions"] if x["type"] == "calc_blocked"]
    assert blocked and all(x["blocked_by"] == ["anchor_amount_cr"] for x in blocked)
    assert all("update_snapshot" in x["actions"] and x["snapshots"] == ["anchor_amount_cr"] for x in blocked)
    # the snapshot payload is validated: full timestamp, a source, and an http(s) URL only
    x = blocked[0]
    ok = {"value": "255.36", "source": "NSE anchor allocation filing", "url": "https://www.nseindia.com/x", "retrieved_at": "2026-10-14T18:30:00+05:30"}
    p = svc._snapshot_payload(CASE, x, {}, ok, None)
    assert p["snapshot"] == "anchor_amount_cr" and p["value"]["tier"] == 5
    for bad in ({**ok, "url": "javascript:alert(1)"}, {**ok, "url": "ftp://x/y"}, {**ok, "retrieved_at": "2026-10-14"}, {**ok, "source": " "}):
        with pytest.raises(Invalid):
            svc._snapshot_payload(CASE, x, {}, bad, None)
    with pytest.raises(Invalid):
        svc._snapshot_payload(CASE, x, {"snapshot": "lot_size"}, ok, None)


# ---------------------------------------------------------------------------- ops
def test_job_failures_are_logged_with_traceback(svc, caplog):
    jid = uuid.uuid4().hex[:12]
    svc.store.insert(S.jobs, id=jid, case_id=CASE, kind="extract:llm", status="queued", progress=0, message="t",
                     created_at="2026-12-19T00:00:00+00:00", created_by="analyst")
    with caplog.at_level(logging.ERROR, logger="ipolens"):
        svc._run_extraction(jid, CASE, "llm", None, ANALYST)           # llm mode without an adapter fails
    assert svc.job(jid)["status"] == "error"
    rec = [r for r in caplog.records if r.name == "ipolens" and jid in r.getMessage()]
    assert rec and rec[0].exc_info


def test_comments_have_the_contract_shape(svc):
    svc.comment(REVIEWER, CASE, "field:revenue_FY26", "check the restated table")
    c = svc.comments(CASE)[-1]
    assert {k: c[k] for k in ("target", "text", "actor", "role")} == {"target": "field:revenue_FY26", "text": "check the restated table",
                                                                      "actor": "reviewer", "role": "reviewer"} and c["at"]
