"""M6 · IC note model.

The note is built as data: sections of labelled lines and tables. Every line is one of
  fact    extracted from a source, with page/snapshot reference
  calc    computed by the engine (formula traceable in the Working)
  system  template prose written by code from verified values (no AI)
  ai      AI-written narrative, number-guarded
  human   written by a person (the recommendation, reviewer notes)
The Word, PDF and on-screen renderings all come from this one model, so they cannot disagree.
Each section has a fingerprint; an approval is valid only while the fingerprint is unchanged.
"""
from __future__ import annotations

import hashlib
import json

from ..calc.engine import CalcEngine
from ..core.numbers import fmt_indian, to_decimal
from .guard import allowed_numbers, unsupported_numbers

disp = CalcEngine.display


def _ref_field(f: dict | None) -> dict:
    if not f:
        return {}
    if f.get("kind") == "snapshot":
        r = f.get("ref", {})
        return {"type": "snapshot", "key": f.get("key"), "source": r.get("source"), "retrieved_at": r.get("retrieved_at"), "tier": r.get("tier")}
    if f.get("kind") == "input":
        return {"type": "input", "key": f.get("key"), "source": "bank input"}
    r = f.get("ref", {})
    return {"type": "field", "key": f.get("key"), "pdf_page": r.get("pdf_page"), "rhp_page": r.get("rhp_page"), "override": f.get("kind") == "override"}


def cite(ref: dict) -> str:
    if not ref:
        return ""
    if ref.get("type") == "field":
        p = f"RHP p.{ref['rhp_page']}" if ref.get("rhp_page") else (f"PDF p.{ref['pdf_page']}" if ref.get("pdf_page") else "RHP")
        return p + (" · reviewer-corrected" if ref.get("override") else "")
    if ref.get("type") == "snapshot":
        return f"{ref.get('source')} · retrieved {ref.get('retrieved_at')}"
    if ref.get("type") == "metric":
        return f"calc: {ref.get('key')}"
    if ref.get("type") == "policy":
        return f"policy {ref.get('key')}"
    return ref.get("source", "")


class NoteBuilder:
    def __init__(self, reg, facts: dict, calc: dict, policy: dict, exceptions: list, outlines: dict, peers: list,
                 gate: dict, approval: dict | None, adapter=None, narrative_cache: dict | None = None):
        self.reg, self.facts, self.calc, self.policy = reg, facts, calc, policy
        self.M = calc["metrics"]
        self.exceptions, self.outlines, self.peers, self.gate, self.approval = exceptions, outlines, peers, gate, approval
        self.adapter = adapter
        self.narrative_cache = narrative_cache if narrative_cache is not None else {}
        self.guard_hits: list[dict] = []

    # ---------------------------------------------------------------- helpers
    def fv(self, k):
        f = self.facts.get(k)
        return None if not f else f.get("value")

    def fdisp(self, k):
        f = self.facts.get(k)
        if not f or f.get("value") is None:
            return "not available"
        return disp(f["value"], f.get("unit")) if f.get("unit") not in ("text", "date") else str(f["value"])

    def mv(self, mid):
        m = self.M.get(mid)
        return to_decimal(m["value"]) if m and m.get("value") is not None and m["status"] in ("ok", "provisional", "flagged", "reviewer_override") else None

    def mdisp(self, mid):
        m = self.M.get(mid)
        if not m:
            return "n/a"
        if m.get("value") is None:
            return f"not computed ({m['status'].replace('_', ' ')})"
        return disp(m["value"], m.get("unit"))

    def fact_line(self, label, k):
        return {"kind": "fact", "label": label, "text": self.fdisp(k), "refs": [_ref_field(self.facts.get(k))]}

    def calc_line(self, label, mid):
        return {"kind": "calc", "label": label, "text": self.mdisp(mid), "refs": [{"type": "metric", "key": mid}]}

    # ---------------------------------------------------------------- sections
    def build(self) -> dict:
        la = self.reg.periods.aliases()["LA"]
        ls = self.reg.periods.aliases()["LS"]
        secs = [self.s_exec(la, ls), self.s_company(), self.s_issue(), self.s_objects(), self.s_fin(), self.s_strengths(),
                self.s_risks(la), self.s_valuation(la, ls), self.s_anchor(), self.s_compliance(), self.s_exceptions(), self.s_reco()]
        titles = {s["id"]: s for s in self.reg.icnote["sections"]}
        for s in secs:
            s["title"] = titles.get(s["id"], {}).get("title", s["id"])
            s["human_only"] = bool(titles.get(s["id"], {}).get("human_only"))
            body = json.dumps({"lines": s.get("lines", []), "tables": s.get("tables", [])}, sort_keys=True, ensure_ascii=False, default=str)
            s["fingerprint"] = hashlib.sha256(body.encode()).hexdigest()[:16]
            s["populated"] = bool(s.get("lines") or s.get("tables"))
        return {"sections": secs, "guard": self.guard_hits}

    def s_exec(self, la, ls):
        issuer = self.fv("company_name") or self.reg.case.get("issuer")
        cnf = next((x for x in self.exceptions if x["id"].startswith("CNF-ISSUE") and x["state"] == "resolved"), None)
        size = self.mdisp("issue_size_cr")
        lines = [{"kind": "system", "text": (
            f"{issuer} ({self.reg.board.upper()}, {', '.join(self.reg.case.get('exchanges', []))}) is offering {self.fdisp('offer_shares')} equity shares "
            f"({str(self.fv('offer_type') or 'offer type not available').lower()}). At the cap price of {self.fdisp('price_band_high')} the issue is "
            f"{size}{' (reviewer-confirmed)' if cnf else ''} and the post-issue market capitalisation {self.mdisp('mcap_cr')}."),
            "refs": [{"type": "field", "key": "offer_shares"}, {"type": "metric", "key": "issue_size_cr"}, {"type": "metric", "key": "mcap_cr"}]}]
        if la:
            lines.append({"kind": "system", "text": (
                f"{la} revenue from operations was {self.fdisp('revenue_' + la)} ({self.mdisp('rev_growth_' + la)} year on year) and PAT "
                f"{self.fdisp('pat_' + la)} ({self.mdisp('pat_growth_' + la)}). The offer is priced at {self.mdisp('pe_' + la)} {la} diluted earnings "
                f"against an RHP peer average of {self.fdisp('peer_pe_avg')}."),
                "refs": [{"type": "field", "key": "revenue_" + la}, {"type": "metric", "key": "pe_" + la}]})
        fired = [s for s in self.calc["signals"] if s["fired"]]
        if fired:
            lines.append({"kind": "calc", "text": "Engine signals: " + "; ".join(s["text"] for s in fired) + ".", "refs": [{"type": "signal", "key": s["id"]} for s in fired]})
        counts = {}
        for r in self.policy["rules"]:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        lines.append({"kind": "calc", "text": "Policy checks: " + ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in sorted(counts.items())) +
                      f" ({self.policy['version']}).", "refs": [{"type": "policy", "key": self.policy["version"]}]})
        lines.append({"kind": "system", "text": self.gate["text"], "refs": []})
        ai = self._ai("exec_summary", "Write one short paragraph (max 90 words) summarising the issuer, the offer and the most important financial trend for a bank's Investment Committee. Do not recommend.")
        if ai:
            lines.append(ai)
        return {"id": "exec_summary", "lines": lines}

    def s_company(self):
        lines = [self.fact_line("Issuer", "company_name"), self.fact_line("Promoters", "promoters")]
        for oid, label in (("business_overview", "Business overview (verbatim)"), ("industry_overview", "Industry overview (verbatim)")):
            o = self.outlines.get(oid, {})
            if o.get("status") == "ok" and o["items"]:
                it = o["items"][0]
                lines.append({"kind": "fact", "label": label, "text": it["text"], "refs": [{"type": "field", "key": f"outline:{oid}", "pdf_page": it["pdf_page"], "rhp_page": it.get("rhp_page")}]})
            else:
                lines.append({"kind": "system", "label": label, "text": "Not available: the section was not found by the outline reader.", "refs": [], "unavailable": True})
        return {"id": "company", "lines": lines}

    def s_issue(self):
        rows = [("Offer type", "f", "offer_type"), ("Shares offered", "f", "offer_shares"), ("Employee reservation", "f", "employee_reservation_shares"),
                ("Face value", "f", "face_value"), ("Price band (floor)", "f", "price_band_low"), ("Price band (cap)", "f", "price_band_high"),
                ("Bid lot", "f", "lot_size"), ("Minimum application at cap", "m", "min_application_inr"), ("Issue size at cap", "m", "issue_size_cr"),
                ("Issue size at floor", "m", "issue_size_floor_cr"), ("Post-issue shares", "f", "post_offer_shares"), ("Post-issue market cap at cap", "m", "mcap_cr"),
                ("Offer as % of post-issue equity", "m", "offer_pct_equity"), ("Anchor bidding date", "f", "anchor_bid_date"), ("Bid/offer opens", "f", "bid_open"),
                ("Bid/offer closes", "f", "bid_close"), ("Book running lead managers", "f", "brlms"), ("Registrar", "f", "registrar")]
        lines = [self.fact_line(l, k) if t == "f" else self.calc_line(l, k) for l, t, k in rows]
        lines.append({"kind": "fact", "label": "Exchanges / board", "text": f"{', '.join(self.reg.case.get('exchanges', []))} · {self.reg.board.upper()}", "refs": [{"type": "case", "source": "case configuration"}]})
        return {"id": "issue", "lines": lines}

    def s_objects(self):
        ot = str(self.fv("offer_type") or "")
        if "Offer for Sale only" in ot:
            lines = [{"kind": "fact", "label": "Use of proceeds", "text": "Pure offer for sale: the company receives no proceeds; all proceeds go to the selling shareholders, net of their share of offer expenses.",
                      "refs": [_ref_field(self.facts.get("offer_type"))]}]
        else:
            lines = [{"kind": "system", "label": "Objects of the issue", "text": "Not extracted in this version: read the RHP section 'Objects of the Offer'.", "refs": [], "unavailable": True}]
        return {"id": "objects", "lines": lines}

    def s_fin(self):
        periods = sorted(self.reg.periods.periods, key=lambda p: p.column)
        cols = ["₹ mn"] + [p.id for p in periods] + ["Source"]
        def frow(label, stem):
            f0 = self.facts.get(f"{stem}_{periods[0].id}") if periods else None
            return [label] + [self.fdisp(f"{stem}_{p.id}").replace("₹", "").replace(" mn", "") for p in periods] + [cite(_ref_field(f0))]
        def mrow(label, stem):
            return [label] + [(self.mdisp(f"{stem}_{p.id}") if f"{stem}_{p.id}" in self.M and self.M[f"{stem}_{p.id}"].get("status") != "not_applicable" else "—") for p in periods] + ["calc"]
        t1 = {"title": "Restated consolidated financials", "kind": "fact", "columns": cols, "rows": [
            frow("Revenue from operations", "revenue"), frow("Total income", "total_income"), mrow("EBITDA", "ebitda"), frow("Profit before tax", "pbt"),
            frow("Profit after tax", "pat"), frow("Diluted EPS (₹)", "eps_diluted"), frow("Total equity", "total_equity"),
            frow("Short-term borrowings", "st_borrowings"), frow("Long-term borrowings", "lt_borrowings"), frow("Net cash from operations", "ocf")]}
        t2 = {"title": "Ratios (computed)", "kind": "calc", "columns": ["Ratio"] + [p.id for p in periods] + ["Source"], "rows": [
            mrow("Revenue growth", "rev_growth"), mrow("PAT growth", "pat_growth"), mrow("EBITDA margin", "ebitda_margin"), mrow("PAT margin", "pat_margin"),
            mrow("Debt / equity", "de"), mrow("Interest cover", "interest_cover"), mrow("Return on average equity", "roe"),
            mrow("Receivable days", "receivable_days"), mrow("Inventory days", "inventory_days"), mrow("OCF / PAT", "ocf_to_pat")]}
        lines = [self.calc_line("Revenue CAGR", "revenue_cagr"), self.calc_line("Periods with negative operating cash flow", "negative_ocf_periods")]
        ls = self.reg.periods.aliases()["LS"]
        if ls:
            lines.append({"kind": "system", "text": f"{ls} figures are for a {self.reg.periods.by_id(ls).months}-month period and are not annualised; growth and day-count ratios are not computed for it.", "refs": []})
        ai = self._ai("financials", "Write one short paragraph (max 100 words) of financial commentary on growth, margins, leverage and cash flow for an Investment Committee. Use only the facts given. Do not recommend.")
        if ai:
            lines.append(ai)
        return {"id": "financials", "lines": lines, "tables": [t1, t2]}

    def s_strengths(self):
        o = self.outlines.get("strengths", {})
        if o.get("status") != "ok":
            return {"id": "strengths", "lines": [{"kind": "system", "text": "Not available: strengths section not found.", "refs": [], "unavailable": True}]}
        return {"id": "strengths", "lines": [{"kind": "fact", "text": it["text"], "refs": [{"type": "field", "key": "outline:strengths", "pdf_page": it["pdf_page"], "rhp_page": it.get("rhp_page")}]} for it in o["items"]]
                + [{"kind": "system", "text": "Strengths are the issuer's own claims as headed in the RHP, listed verbatim; they are not the bank's assessment.", "refs": []}]}

    def s_risks(self, la):
        lines = [{"kind": "calc", "text": s["text"], "severity": s["severity"], "refs": [{"type": "signal", "key": s["id"]}]} for s in self.calc["signals"] if s["fired"]]
        lines.append(self.fact_line("Credit rating", "credit_rating"))
        o = self.outlines.get("risk_factors", {})
        for it in (o.get("items") or [])[:8]:
            lines.append({"kind": "fact", "label": f"Risk factor {it.get('n', '')}".strip(), "text": it["text"], "refs": [{"type": "field", "key": "outline:risk_factors", "pdf_page": it["pdf_page"], "rhp_page": it.get("rhp_page")}]})
        ai = self._ai("risks", "Write one short paragraph (max 90 words) on the key risks visible in these numbers and signals for an Investment Committee. Do not recommend.")
        if ai:
            lines.append(ai)
        return {"id": "risks", "lines": lines}

    def s_valuation(self, la, ls):
        lines = [self.calc_line(f"P/E at cap on {la} diluted EPS", f"pe_{la}"), self.fact_line("RHP peer average P/E", "peer_pe_avg"),
                 self.calc_line("Premium (+)/discount (−) to peer average", "pe_vs_peers_pct"), self.fact_line("Lowest peer P/E", "peer_pe_low"),
                 self.calc_line("Premium (+)/discount (−) to cheapest peer", "pe_vs_peer_low_pct")]
        if ls:
            lines.append(self.calc_line(f"Price to NAV ({ls})", f"pb_{ls}"))
        lines.append(self.fact_line(f"RoNW {la} (RHP)", f"ronw_{la}"))
        lines.append(self.calc_line(f"Return on average equity {la} (computed)", f"roe_{la}"))
        tables = []
        if self.peers:
            tables.append({"title": "Listed peers (RHP)", "kind": "fact", "columns": ["Company", "Basis", "Revenue ₹ mn", "P/E", "Diluted EPS ₹", "RoNW %", "NAV ₹", "Source"],
                           "rows": [[p["name"], p["basis"], fmt_indian(p.get("revenue_mn")), fmt_indian(p.get("pe")) if p.get("pe") else "NA",
                                     fmt_indian(p.get("eps_diluted")), fmt_indian(p.get("ronw")) if p.get("ronw") else "NA", fmt_indian(p.get("nav")), f"RHP p.{p.get('rhp_page')}"] for p in self.peers]})
        return {"id": "valuation", "lines": lines, "tables": tables}

    def s_anchor(self):
        tie = next((t for t in self.calc["tie_outs"] if t["id"] == "TI_ANCHOR_PRICE"), None)
        lines = [self.fact_line("Anchor shares allotted", "anchor_shares"), self.fact_line("Anchor book", "anchor_amount_cr"),
                 self.calc_line("Anchor book as % of issue", "anchor_pct_issue"), self.calc_line("Anchor shares as % of offer", "anchor_shares_pct_offer"),
                 self.calc_line("Allocation price implied by the anchor filing", "anchor_implied_price")]
        if tie:
            lines.append({"kind": "calc", "text": f"Tie-out: {tie['label']} — {tie['status']}" + (f" ({tie['detail']})" if tie.get("detail") else ""), "refs": [{"type": "tie_out", "key": tie["id"]}]})
        lines.append({"kind": "system", "text": "Anchor investor names and per-investor allocation are not in this case's evidence set (no anchor allocation file supplied), so investor-level concentration is not assessed.", "refs": [], "unavailable": True})
        return {"id": "anchor", "lines": lines}

    def s_compliance(self):
        t = {"title": f"Investment Policy {self.policy['version']} ({self.policy['status']})", "kind": "calc",
             "columns": ["Rule", "Clause", "Threshold", "Actual", "Status", "Reviewer note"],
             "rows": [[r["label"], (r.get("bank_clause") or "unmapped") + " · " + (r.get("clause") or ""), r.get("threshold", ""), r.get("actual", ""), r["status"].replace("_", " "), r.get("reviewer_note", "")] for r in self.policy["rules"]]}
        lt = {"title": "Limits: utilisation and headroom", "kind": "calc", "columns": ["Limit", "Limit ₹ Cr", "Used ₹ Cr", "Proposed ₹ Cr", "After ₹ Cr", "Headroom ₹ Cr", "Status"],
              "rows": [[l["label"], fmt_indian(l["limit"]), fmt_indian(l["used"]), fmt_indian(l["proposed"]), fmt_indian(l["after"]), fmt_indian(l["headroom"]), l["status"]] for l in self.policy["limits"]]}
        lines = [self.calc_line("Proposed bid (whole lots, at cap)", "proposed_amount_cr"), self.calc_line("Proposed shares", "proposed_shares"),
                 self.calc_line("Max shares under the holding cap", "max_holding_shares"), self.calc_line("Stop-loss trigger", "stop_loss_price")]
        if self.policy.get("uncertain"):
            lines.append({"kind": "system", "text": "Policy version caveat: " + "; ".join(self.policy["uncertain"]) + ".", "refs": []})
        return {"id": "compliance", "lines": lines, "tables": [t, lt]}

    def s_exceptions(self):
        rows = []
        for x in self.exceptions:
            r = x.get("resolution") or {}
            v = r.get("value") if r else None
            if isinstance(v, dict):
                v = ", ".join(f"{k} = {val}" for k, val in v.items() if k != "source")
            rows.append([x["id"], x["severity"], x["state"], x["title"], (r.get("action", "").replace("_", " ") + (f" → {v}" if v not in (None, "") else "")) if r else "",
                         r.get("reason", ""), r.get("actor", "")])
        return {"id": "exceptions", "lines": [], "tables": [{"title": "Exception register", "kind": "system", "columns": ["ID", "Severity", "State", "Exception", "Decision", "Reason", "By"], "rows": rows}]}

    def s_reco(self):
        a = self.approval
        if a:
            lines = [{"kind": "human", "label": "Recommendation", "text": a["recommendation"], "refs": []},
                     {"kind": "human", "label": "Proposed amount", "text": a.get("amount") or "—", "refs": []},
                     {"kind": "human", "label": "Conditions", "text": a.get("conditions") or "—", "refs": []},
                     {"kind": "human", "label": "Approved by", "text": f"{a['actor']} · {a['at']} · note fingerprint {a.get('note_fingerprint', '')}", "refs": []}]
        else:
            lines = [{"kind": "human", "label": "Recommendation", "text": "[To be written by the approver. IPOLens never makes or executes an investment decision.]", "refs": [], "placeholder": True},
                     {"kind": "system", "text": self.gate["text"], "refs": []}]
        return {"id": "recommendation", "lines": lines}

    # ---------------------------------------------------------------- AI narrative
    def _ai(self, section: str, instruction: str) -> dict | None:
        if not self.adapter:
            return None
        facts = {k: (str(f["value"]) if f.get("value") is not None else None) for k, f in self.facts.items() if f.get("kind") in ("field", "override", "snapshot") and f.get("value") is not None}
        mets = {k: m["value_display"] for k, m in self.M.items() if m.get("value") is not None}
        sig = [s["text"] for s in self.calc["signals"] if s["fired"]]
        user = (f"{instruction}\nUse ONLY these verified facts (₹ mn unless the key ends in _cr) and computed metrics. Do not introduce any other number. "
                f"Return JSON {{\"paragraph\": \"...\"}}.\nFACTS: {json.dumps(facts, ensure_ascii=False)}\nMETRICS: {json.dumps(mets, ensure_ascii=False)}\nSIGNALS: {json.dumps(sig, ensure_ascii=False)}")
        try:
            r = self.adapter.complete_json("You write neutral, factual credit-committee prose. You never recommend investing or not investing.", user, purpose=f"narrative:{section}")
            text = str(r.get("paragraph", "")).strip()
        except Exception as e:  # narrative is optional: the note stands without it
            return {"kind": "system", "text": f"AI narrative unavailable ({type(e).__name__}); template text only.", "refs": []}
        allowed = allowed_numbers([f.get("value") for f in self.facts.values()] + [m.get("value") for m in self.M.values()])
        bad = unsupported_numbers(text, allowed)
        if bad:
            self.guard_hits.append({"section": section, "numbers": bad})
            return {"kind": "ai", "text": "[Blocked by the number guard: this AI paragraph contained numbers that match no verified fact or calculation: " + ", ".join(bad) + ".]",
                    "blocked_text": text, "refs": [], "model": self.adapter.name}
        return {"kind": "ai", "text": text, "refs": [], "model": self.adapter.name}
