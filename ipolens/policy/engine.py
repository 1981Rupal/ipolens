"""M5 · Investment Policy engine.

Rules are typed handlers configured in a versioned policy YAML. Each produces a Compliance Test
Record: rule, policy clause, threshold, actual value, status, reviewer note.

Status vocabulary (never just pass/fail):
  pass | fail | conditional | manual_review | pending | monitor | not_applicable
A missing input always gives `pending`, never `pass`. A reviewer can change a manual_review
outcome (with a reason); a fail can be acknowledged but never turned into a pass.
"""
from __future__ import annotations

import re
from decimal import Decimal

from ..core.config import Registry
from ..core.numbers import fmt_indian, to_decimal

OPS = {">=": lambda a, b: a >= b, ">": lambda a, b: a > b, "<=": lambda a, b: a <= b, "<": lambda a, b: a < b}
# A long-term grade stands alone as a token: "A1+" / "A4" (short-term scales) never read as grade A.
RATING_RX = re.compile(r"(?<![A-Z0-9])(AAA|AA[+-]?|A[+-]?|BBB[+-]?|BB[+-]?|B[+-]?|C|D)(?![A-Z0-9+-])"
                       r"(?:\s*[/;,]\s*|\s*\(\s*|\s+)?(STABLE|POSITIVE|NEGATIVE|DEVELOPING|WATCH)?")
AGENCY_RX = re.compile(r"(CRISIL|ICRA|CARE|IND|INDIA RATINGS|BWR|BRICKWORK|ACUITE|INFOMERICS|FITCH|MOODY'?S|S&P|\])\W{0,3}$")


def parse_rating(txt: str | None, scale: list[str]) -> dict | None:
    """'BBB+/Stable (Crisil), A2 short term' -> grade BBB+, outlook STABLE. Short-term grades (A1+..A4)
    are not on the long-term scale and are skipped. A bare single-letter grade (A, B, C, D) counts only
    with an outlook or right after an agency name, so prose such as 'Not rated. A company...' is not a rating."""
    if not txt:
        return None
    up = str(txt).upper().replace("−", "-").replace("–", "-")
    for m in RATING_RX.finditer(up):
        g = m.group(1)
        if g not in scale:
            continue
        if len(g) == 1 and not m.group(2) and not AGENCY_RX.search(up[:m.start()]):
            continue
        return {"grade": g, "idx": scale.index(g), "outlook": m.group(2) or ""}
    return None


class PolicyEngine:
    def __init__(self, reg: Registry):
        self.reg = reg
        self.pol = reg.policy
        self.params = self.pol.get("parameters", {})

    def run(self, facts: dict, metrics: dict, inputs: dict, overrides: dict[str, dict]) -> dict:
        self.facts, self.metrics, self.inputs = facts, metrics, inputs
        out = []
        for r in self.pol.get("rules", []):
            rec = {"id": r["id"], "label": r["label"], "type": r["type"], "clause": r.get("clause", {}).get("ref"),
                   "bank_clause": r.get("clause", {}).get("bank_clause"), "threshold": "", "actual": "",
                   "status": "pending", "detail": "", "inputs": [], "reviewer_note": ""}
            if self.reg.board not in r.get("applies_to", ["mainboard", "sme"]):
                rec.update(status="not_applicable", detail=f"rule does not apply to {self.reg.board.upper()} issues under this policy version")
            else:
                getattr(self, "_" + r["type"])(r.get("params", {}), rec)
            ov = overrides.get("POL-" + r["id"])
            if ov:
                rec["system_status"] = rec["status"]
                if rec["status"] == "fail" and ov.get("outcome") == "pass":
                    rec["reviewer_note"] = f"{ov['actor']}: attempted to pass a failed rule; refused. Reason given: {ov['reason']}"
                else:
                    rec["status"] = ov.get("outcome") or rec["status"]
                    rec["reviewer_note"] = f"{ov['actor']} ({ov.get('role', '')}): {ov['reason']}"
                    rec["reviewed"] = True
            out.append(rec)
        limits = [self._limit(l) for l in self.pol.get("limits", [])]
        uncertain = []
        if self.pol.get("status") != "approved":
            uncertain.append(f"policy version {self.pol['policy_id']}-{self.pol['version']} is '{self.pol.get('status')}', not approved")
        unmapped = [r["id"] for r in self.pol.get("rules", []) if not r.get("clause", {}).get("bank_clause")]
        if unmapped:
            uncertain.append(f"{len(unmapped)} rule(s) not mapped to a bank policy clause: {', '.join(unmapped)}")
        return {"version": f"{self.pol['policy_id']}-{self.pol['version']}", "status": self.pol.get("status"),
                "source": self.pol.get("source"), "rules": out, "limits": limits, "uncertain": uncertain}

    # ------------------------------------------------------------------ helpers
    def _m(self, mid):
        m = self.metrics.get(mid)
        if not m or m.get("value") is None or m["status"] not in ("ok", "provisional", "flagged", "reviewer_override"):
            return None, m
        return to_decimal(m["value"]), m

    def _f(self, key):
        f = self.facts.get(key)
        if not f or f.get("value") is None or f.get("locked"):
            return None
        return f["value"]

    def _p(self, name):
        return to_decimal(self.params.get(name))

    # ------------------------------------------------------------------ rule types
    def _rating_floor(self, p, rec):
        scale = self.pol.get("rating_scale", [])
        txt = self._f(p["field"])
        rec["threshold"] = f"≥ {p['min_grade']} with outlook {'/'.join(o.title() for o in p['pass_outlooks'])}"
        rec["inputs"] = [p["field"]]
        if txt is None:
            rec["detail"] = "credit rating not found in the documents; supply it with its source"
            return
        r = parse_rating(txt, scale)
        rec["actual"] = str(txt)
        if not r:
            rec.update(status="manual_review", detail="rating text could not be read on the long-term scale")
            return
        floor = scale.index(p["min_grade"])
        if r["idx"] > floor:
            rec.update(status="fail", detail=f"{r['grade']} is below {p['min_grade']}")
        elif not r["outlook"]:
            rec.update(status="manual_review", detail=f"{r['grade']} meets the grade; outlook not stated")
        elif r["outlook"] in p.get("review_outlooks", []):
            rec.update(status="manual_review", detail=f"{r['grade']} meets the grade; outlook {r['outlook'].lower()} needs judgement")
        elif r["outlook"] in p["pass_outlooks"]:
            rec.update(status="pass", detail=f"{r['grade']}/{r['outlook'].title()} meets ≥ {p['min_grade']}/Stable")
        else:
            rec.update(status="manual_review", detail=f"outlook '{r['outlook']}' not covered by the rule")

    def _metric_threshold(self, p, rec):
        v, m = self._m(p["metric"])
        thr = self._p(p["value_param"])
        sym = {">=": "≥", ">": ">", "<=": "≤", "<": "<"}[p["op"]]
        num = fmt_indian(thr, 0 if thr == thr.to_integral_value() else 2)
        rec["threshold"] = f"{sym} ₹{num} Cr" if p.get("unit") == "INR Cr" else f"{sym} {num}{'%' if p.get('unit') == '%' else ''}"
        rec["inputs"] = [p["metric"]]
        if v is None:
            rec["detail"] = f"{p['metric']} not available ({(m or {}).get('status', 'missing')})"
            return
        unit = p.get("unit", "")
        rec["actual"] = (f"₹{fmt_indian(v)} Cr" if unit == "INR Cr" else f"{fmt_indian(v)}%" if unit == "%" else fmt_indian(v))
        if p.get("basis"):
            rec["actual"] += f" ({p['basis'].split(';')[0]})"
        if OPS[p["op"]](v, thr):
            rec.update(status="pass", detail=f"meets {rec['threshold']}")
        else:
            rec.update(status=p.get("on_below", "fail"), detail=f"below {rec['threshold']}" + (f"; basis: {p['basis']}" if p.get("basis") else ""))
        if m and m["status"] == "provisional" and rec["status"] == "pass":
            rec.update(status="conditional", detail=rec["detail"] + "; conditional on unverified inputs")

    def _profit_track(self, p, rec):
        annual = self.reg.periods.annual[: p["full_years"]]
        rec["threshold"] = f"PAT > 0 in each of the last {p['full_years']} full years"
        keys = [f"{p['field']}_{a.id}" for a in annual]
        rec["inputs"] = keys
        if len(annual) < p["full_years"]:
            rec.update(status="manual_review", detail=f"only {len(annual)} full year(s) of restated results in the document")
            return
        vals = [to_decimal(self._f(k)) for k in keys]
        if any(v is None for v in vals):
            rec["detail"] = "PAT missing for: " + ", ".join(k for k, v in zip(keys, vals) if v is None)
            return
        rec["actual"] = " · ".join(f"{a.id} ₹{fmt_indian(v)} mn" for a, v in zip(annual, vals))
        if any(v <= 0 for v in vals):
            rec.update(status="fail", detail="a loss (or nil profit) in a full year: " + ", ".join(a.id for a, v in zip(annual, vals) if v <= 0))
            return
        stubs = self.reg.periods.stubs
        if stubs:
            sk = f"{p['field']}_{stubs[0].id}"
            sv = to_decimal(self._f(sk))
            rec["inputs"].append(sk)
            if sv is not None and sv < 0:
                rec.update(status=p.get("stub_loss", "manual_review"),
                           detail=f"all {p['full_years']} full years profitable, but the latest stub period ({stubs[0].id}) shows a loss of ₹{fmt_indian(abs(sv))} mn. The policy wording must decide whether a stub loss counts.")
                return
        rec.update(status="pass", detail=f"profitable in each of the last {p['full_years']} full years")

    def _holding_cap(self, p, rec):
        cap = self._p(p["cap_param"])
        rec["threshold"] = f"< {fmt_indian(cap)}% of post-issue equity"
        rec["inputs"] = [p["holding_metric"], p["max_metric"], p["amount_metric"]]
        h, _ = self._m(p["holding_metric"])
        mx, _ = self._m(p["max_metric"])
        amt, _ = self._m(p["amount_metric"])
        if h is None:
            rec["detail"] = "proposed bid or post-issue share count not available"
            return
        shares, _ = self._m("proposed_shares")
        rec["actual"] = f"₹{fmt_indian(amt)} Cr → {fmt_indian(shares, 0)} shares = {fmt_indian(h, 4)}%"
        rec["status"] = "pass" if h < cap else "fail"
        rec["detail"] = (f"max bid ₹{fmt_indian(mx)} Cr; headroom ₹{fmt_indian(mx - amt)} Cr" if mx is not None else "")
        rec["utilisation_pct"] = float(h / cap * 100) if cap else None

    def _exposure_cap(self, p, rec):
        cap = self._p(p["cap_param"])
        rec["threshold"] = f"≤ ₹{fmt_indian(cap, 0)} Cr per industry/group"
        rec["inputs"] = [p["existing_input"], p["amount_metric"]]
        ex = to_decimal(self.inputs.get(p["existing_input"], {}).get("value"))
        amt, _ = self._m(p["amount_metric"])
        if ex is None:
            rec["detail"] = "needs the existing industry/group exposure from the Capital Market Exposure summary"
            rec["needs_input"] = p["existing_input"]
            return
        if amt is None:
            rec["detail"] = "proposed amount not available"
            return
        after = ex + amt
        rec["actual"] = f"₹{fmt_indian(ex)} Cr existing + ₹{fmt_indian(amt)} Cr proposed = ₹{fmt_indian(after)} Cr"
        rec["status"] = "pass" if after <= cap else "fail"
        rec["detail"] = f"headroom ₹{fmt_indian(cap - after)} Cr; utilisation {fmt_indian(after / cap * 100)}%"
        rec["utilisation_pct"] = float(after / cap * 100)

    def _stop_loss(self, p, rec):
        v, _ = self._m(p["metric"])
        pct = self._p(p["pct_param"])
        rec["threshold"] = f"exit review at {fmt_indian(pct, 0)}% below acquisition price"
        rec["inputs"] = [p["metric"]]
        if v is None:
            rec["detail"] = "cap price not available"
            return
        cost = to_decimal(self._f("price_band_high"))
        rec.update(status="monitor", actual=f"trigger ₹{fmt_indian(v)} on ₹{fmt_indian(cost)} cost (cap price; replace with allotment price after listing)",
                   detail="post-listing monitoring rule; becomes active once shares are allotted")

    def _limit(self, l: dict) -> dict:
        rec = {"id": l["id"], "label": l["label"], "status": "pending", "limit": None, "used": None, "proposed": None,
               "after": None, "headroom": None, "utilisation_pct": None, "detail": ""}
        lim = to_decimal(self.inputs.get(l["limit_input"], {}).get("value"))
        used = to_decimal(self.inputs.get(l["used_input"], {}).get("value"))
        amt, _ = self._m("proposed_amount_cr")
        if lim is None or used is None:
            rec["detail"] = "needs " + " and ".join(x for x, v in ((l["limit_input"], lim), (l["used_input"], used)) if v is None) + " from the CME summary"
            rec["needs_input"] = [x for x, v in ((l["limit_input"], lim), (l["used_input"], used)) if v is None]
            return rec
        if amt is None:
            rec["detail"] = "proposed amount not available"
            return rec
        after = used + amt
        rec.update(limit=str(lim), used=str(used), proposed=str(amt), after=str(after), headroom=str(lim - after),
                   utilisation_pct=float(after / lim * 100) if lim else None,
                   status="pass" if after <= lim else "fail",
                   detail=f"₹{fmt_indian(used)} Cr used + ₹{fmt_indian(amt)} Cr proposed = ₹{fmt_indian(after)} Cr of ₹{fmt_indian(lim)} Cr; headroom ₹{fmt_indian(lim - after)} Cr")
        return rec


def conclusion_gate(exceptions: list[dict], policy: dict) -> dict:
    """The system never recommends. It only says whether the case is ready for a person to write
    the recommendation, and if not, exactly why."""
    reasons = []
    open_high = [x for x in exceptions if x["state"] == "open" and x["severity"] == "high"]
    if open_high:
        reasons.append(f"{len(open_high)} open high-severity exception(s)")
    pend = [r["id"] for r in policy["rules"] if r["status"] in ("pending", "manual_review")]
    if pend:
        reasons.append("policy checks awaiting input or judgement: " + ", ".join(pend))
    lim = [l["id"] for l in policy["limits"] if l["status"] == "pending"]
    if lim:
        reasons.append("limits awaiting CME inputs: " + ", ".join(lim))
    breaches = [r["id"] for r in policy["rules"] if r["status"] == "fail"] + [l["id"] for l in policy["limits"] if l["status"] == "fail"]
    state = "withheld" if reasons else ("ready_with_breaches" if breaches else "ready_for_recommendation")
    return {"state": state, "reasons": reasons, "breaches": breaches,
            "draft_policy": policy.get("status") != "approved",     # an approval is then "under a draft policy"
            "text": {"withheld": "Conclusion withheld: " + "; ".join(reasons) + ".",
                     "ready_with_breaches": "All inputs resolved. Policy breach(es) recorded: " + ", ".join(breaches) + ". The approver must address them in the recommendation.",
                     "ready_for_recommendation": "All inputs resolved and all checks clear. Ready for the approver's recommendation."}[state]}
