"""Accuracy against ground truth.

Extraction: every field compared with the hand-labelled gold set (value and cited page).
Calculation: every key metric compared with a value computed independently here, by hand, from
gold inputs with Python's exact Fraction type (not with the engine), so a bug in the engine
cannot hide by agreeing with itself.
"""
import threading
from decimal import Decimal
from fractions import Fraction as Fr

from ipolens.core.numbers import values_equal

G = lambda gold, k: Fr(str(gold[k]["value"]))


def test_pattern_reader_matches_gold(extraction, gold):
    merged = extraction["merged"]
    wrong = [k for k, g in gold.items() if not (k in merged and values_equal(merged[k]["value"], g["value"], g["unit"]))]
    assert wrong == []
    pages = [k for k, g in gold.items() if merged[k]["pdf_page"] != g["pdf_page"]]
    assert pages == []


def test_every_field_verified_with_evidence(snap):
    s = snap["summary"]
    assert s["fields_verified"] == s["fields_total"] == 91
    for f in snap["fields"].values():
        assert f["pdf_page"] and f["excerpt"], f["key"]


def test_calculations_match_independent_hand_computation(snap, gold):
    M = {k: Decimal(m["value"]) for k, m in snap["metrics"].items() if m.get("value") is not None}
    g = lambda k: G(gold, k)
    price, low, lot = Fr(700), Fr(665), Fr(21)
    expected = {
        "issue_size_cr": g("offer_shares") * price / 10**7,
        "issue_size_floor_cr": g("offer_shares") * low / 10**7,
        "mcap_cr": g("post_offer_shares") * price / 10**7,
        "employee_discount_cr": g("employee_reservation_shares") * 65 / 10**7,
        "offer_pct_equity": g("offer_shares") / g("post_offer_shares") * 100,
        "pe_FY26": price / g("eps_diluted_FY26"),
        "pe_vs_peers_pct": (price / g("eps_diluted_FY26") / g("peer_pe_avg") - 1) * 100,
        "pb_Q1FY27": price / g("nav_Q1FY27"),
        "rev_growth_FY26": (g("revenue_FY26") / g("revenue_FY25") - 1) * 100,
        "rev_growth_FY25": (g("revenue_FY25") / g("revenue_FY24") - 1) * 100,
        "pat_growth_FY26": (g("pat_FY26") / g("pat_FY25") - 1) * 100,
        "ebitda_FY26": g("pbt_FY26") + g("finance_costs_FY26") + g("depreciation_FY26") - g("other_income_FY26"),
        "ebitda_margin_FY26": (g("pbt_FY26") + g("finance_costs_FY26") + g("depreciation_FY26") - g("other_income_FY26")) / g("revenue_FY26") * 100,
        "pat_margin_FY26": g("pat_FY26") / g("total_income_FY26") * 100,
        "de_FY26": (g("st_borrowings_FY26") + g("lt_borrowings_FY26")) / g("total_equity_FY26"),
        "roe_FY26": g("pat_FY26") / ((g("total_equity_FY26") + g("total_equity_FY25")) / 2) * 100,
        "anchor_pct_issue": Fr("255.36") / (g("offer_shares") * price / 10**7) * 100,
        "max_holding_shares": Fr(572820),             # strictly below 1% of 5,72,82,100 (exactly 5,72,821 is 1.000%)
        "max_bid_cr": Fr(572820) * price / 10**7,
        "proposed_lots": Fr(17006),                   # floor(25 Cr / (700 × 21))
        "proposed_shares": Fr(17006 * 21),
        "stop_loss_price": Fr(665),
        "negative_ocf_periods": Fr(3),
    }
    bad = {k: (float(v), float(M.get(k, 0))) for k, v in expected.items() if abs(Fr(str(M[k])) - v) > Fr(1, 10**20)}
    assert bad == {}, bad
    assert len(expected) >= 20


def test_known_headline_numbers(snap):
    m = snap["metrics"]
    assert m["issue_size_cr"]["value_display"] == "₹852.18 Cr"
    assert m["mcap_cr"]["value_display"] == "₹4,009.75 Cr"
    assert m["pe_FY26"]["value_display"] == "78.83×"


def test_all_tie_outs_pass_on_tonbo(snap):
    assert {t["id"]: t["status"] for t in snap["tie_outs"] if t["status"] != "pass"} == {}


def test_issue_size_conflict_explained_not_resolved(snap):
    c = next(x for x in snap["exceptions"] if x["id"] == "CNF-ISSUE_SIZE")
    assert c["state"] == "open" and "employee discount" in c["detail"]
    assert snap["gate"]["state"] == "withheld"


def test_snapshot_is_deterministic_across_threads(reg, doc, extraction, snap):
    """Same inputs on another thread (fresh Decimal context) must give a bit-identical snapshot."""
    import datetime as dt
    from ipolens.pipeline import compute
    at = dt.datetime.fromisoformat(snap["computed_at"])
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("s", compute(reg, doc, extraction, [], at=at)))
    t.start(); t.join()
    again = compute(reg, doc, extraction, [], at=at)
    assert out["s"]["snapshot_sha256"] == again["snapshot_sha256"]


def test_period_detection_matches_case_config(reg, doc):
    from ipolens.ingest.periods import detect_periods
    got = [(p["id"], p["type"], p["months"], p["end"], p["column"]) for p in detect_periods(doc)]
    want = [(p.id, p.type, p.months, p.end, p.column) for p in reg.periods.periods]
    assert got == want


def test_outlines_read_from_typography(extraction):
    o = extraction["outlines"]
    assert o["strengths"]["status"] == "ok" and o["strengths"]["items"][0]["text"].startswith("Leading defence technology")
    assert o["risk_factors"]["items"][0]["pdf_page"] == 27


def test_peer_table_discovered(extraction):
    names = [p["name"] for p in extraction["peers"]]
    assert names[0] == "Our Company" and "Bharat Electronics Limited" in names and len(names) == 6
