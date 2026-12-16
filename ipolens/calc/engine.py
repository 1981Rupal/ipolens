"""M4 · Calculation engine: metrics, tie-outs, cross-source checks and engine signals.

Deterministic and exact: Decimal arithmetic on unrounded inputs, display rounding only at the edge.
Every metric carries its formula, every input with its source (page, snapshot or reviewer input),
its period, and an explicit status when it cannot be computed:
  blocked          an input is missing or locked by an open conflict
  not_meaningful   a denominator that must be positive is zero or negative (e.g. P/E on a loss)
  division_by_zero a zero denominator anywhere in the formula
  non_comparable   inputs come from periods of different type or length (e.g. quarter vs year)
  unit_mismatch    an input is not in the unit the formula expects
  flagged          computed, but divided by a negative number somewhere: read with care
  provisional      computed from at least one input that is not yet verified
"""
from __future__ import annotations

import re
from decimal import Decimal

from ..core.config import Registry
from ..core.numbers import fmt_indian, jsonable, to_decimal
from .expr import Formula, FormulaError, safe_float


USABLE = ("ok", "provisional", "flagged", "reviewer_override")


class Fact(dict):
    """value (Decimal or str), unit, kind (field|snapshot|input|policy|constant|override), ref, verified, period"""


def _prefix_expand(text: str, facts: dict[str, Fact]) -> str:
    def rep(m):
        keys = sorted(k for k, f in facts.items() if k.startswith(m.group(1)) and f.get("dynamic"))
        return ", ".join(keys) if keys else "__no_rows__"
    return re.sub(r"\{prefix:([a-z_]+)\}", rep, text)


class CalcEngine:
    def __init__(self, reg: Registry):
        self.reg = reg
        self.mdefs = {m["id"]: m for m in reg.metrics}

    # ------------------------------------------------------------------ metrics
    def run(self, facts: dict[str, Fact], metric_overrides: dict[str, dict] | None = None) -> dict:
        self.facts = facts
        self.overrides = metric_overrides or {}
        self.metrics: dict[str, dict] = {}
        self._stack: list[str] = []
        for mid in self.mdefs:
            self._metric(mid)
        for na in self.reg.metrics_na:
            self.metrics.setdefault(na["id"], {"id": na["id"], "label": na["label"], "status": "not_applicable",
                                               "detail": na["reason"], "value": None, "inputs": [], "formula": "", "unit": ""})
        tie = [self._tie_out(t) for t in self.reg.tie_outs]
        cross = [self._cross(c) for c in self.reg.cross_source]
        sig = [self._signal(s) for s in self.reg.signals]
        return {"metrics": self.metrics, "tie_outs": tie, "cross_source": cross, "signals": sig}

    def _value(self, name: str) -> Decimal | None:
        if name in self.mdefs:
            m = self._metric(name)
            return to_decimal(m["value"]) if m["status"] in USABLE else None
        f = self.facts.get(name)
        if f is None or f.get("value") is None or f.get("locked"):
            return None
        return to_decimal(f["value"])

    def _metric(self, mid: str) -> dict:
        if mid in self.metrics:
            return self.metrics[mid]
        if mid in self._stack:
            raise FormulaError("syntax", f"circular metric definition: {' -> '.join(self._stack + [mid])}")
        self._stack.append(mid)
        m = self.mdefs[mid]
        text = _prefix_expand(m["formula"], self.facts)
        rec = {"id": mid, "label": m["label"], "category": m.get("category", "other"), "unit": m.get("unit", ""),
               "formula": m["formula"], "formula_expanded": text, "value": None, "status": "ok", "detail": "",
               "flags": [], "inputs": [], "depends_on": []}
        try:
            fx = Formula(text)
        except FormulaError as e:
            rec.update(status="error", detail=e.detail)
            self._stack.pop()
            self.metrics[mid] = rec
            return rec
        consts = self.reg.constants
        missing, unverified, periods = [], [], set()
        for n in fx.names:
            if n in self.mdefs:
                rec["depends_on"].append(n)
                dm = self._metric(n)
                rec["inputs"].append({"name": n, "kind": "metric", "value": dm["value"], "unit": dm.get("unit"), "status": dm["status"]})
                if dm["status"] not in USABLE:
                    missing.append(f"{n} ({dm['status']})")
                if dm["status"] == "provisional":
                    unverified.append(n)
                continue
            if n in consts:
                rec["inputs"].append({"name": n, "kind": "constant", "value": jsonable(to_decimal(consts[n]))})
                continue
            f = self.facts.get(n)
            if f is None or f.get("value") is None or f.get("locked"):
                missing.append(n + (" (locked: open conflict)" if f is not None and f.get("locked") else ""))
                rec["inputs"].append({"name": n, "kind": (f or {}).get("kind", "field"), "value": None})
                continue
            rec["inputs"].append({"name": n, "kind": f.get("kind"), "value": jsonable(to_decimal(f["value"])) if f.get("unit") not in ("text", "date") else f["value"],
                                  "unit": f.get("unit"), "period": f.get("period"), "ref": f.get("ref"), "verified": f.get("verified", True)})
            if not f.get("verified", True):
                unverified.append(n)
            if f.get("period") and f.get("period") != "-":
                periods.add(f["period"])
        rec["period"] = ", ".join(sorted(periods)) if periods else "-"
        if missing:
            rec.update(status="blocked", detail="missing: " + ", ".join(missing))
        else:
            # units
            for n, want in (m.get("units") or {}).items():
                f = self.facts.get(n)
                if f is not None and f.get("unit") != want:
                    rec.update(status="unit_mismatch", detail=f"{n} is in {f.get('unit')}, formula expects {want}")
            # period comparability
            comp = [self.facts.get(n) for n in m.get("comparable", [])]
            if rec["status"] == "ok" and all(comp) and comp:
                kinds = {(self._ptype(c.get("period"))) for c in comp}
                if len(kinds) > 1:
                    rec.update(status="non_comparable",
                               detail="inputs come from non-comparable periods: " + ", ".join(f"{n}={self.facts[n].get('period')}" for n in m["comparable"]))
            if rec["status"] == "ok":
                negs = []
                try:
                    val = fx.evaluate(lambda n: consts_dec(n, consts) if n in consts else self._value(n),
                                      positive=set(m.get("positive", [])),
                                      on_division=lambda src, b: negs.append(src) if b < 0 else None)
                    if isinstance(val, bool):
                        val = Decimal(int(val))
                    rec["value"] = jsonable(val)
                    if negs:
                        rec["status"] = "flagged"
                        rec["flags"].append("negative denominator: " + ", ".join(negs))
                        rec["detail"] = "computed with a negative denominator; read with care"
                    elif unverified:
                        rec["status"] = "provisional"
                        rec["detail"] = "uses unverified input(s): " + ", ".join(unverified)
                except FormulaError as e:
                    rec.update(status={"missing_input": "blocked"}.get(e.code, e.code), detail=e.detail)
        ov = self.overrides.get(mid)
        if ov:
            rec["computed_value"], rec["computed_status"] = rec["value"], rec["status"]
            rec.update(value=jsonable(to_decimal(ov["value"])), status="reviewer_override",
                       detail=f"reviewer selected {ov['value']} ({ov.get('source', '')}); computed value {rec['computed_value']} kept for audit")
        rec["value_display"] = self.display(rec["value"], rec["unit"])
        self._stack.pop()
        self.metrics[mid] = rec
        return rec

    def _ptype(self, pid: str | None):
        p = self.reg.periods.by_id(pid or "")
        return (p.type, p.months) if p else ("-", 0)

    # ------------------------------------------------------------------ checks
    def _eval(self, text: str):
        text = _prefix_expand(text, self.facts)
        fx = Formula(text)
        consts = self.reg.constants
        return fx.evaluate(lambda n: consts_dec(n, consts) if n in consts else self._value(n)), fx

    def _tie_out(self, t: dict) -> dict:
        rec = {"id": t["id"], "label": t["label"], "lhs_formula": t["lhs"], "rhs_formula": t["rhs"], "status": "pass", "detail": "", "fields": []}
        w = t.get("when")
        if w:
            f = self.facts.get(w["field"])
            if not f or w.get("contains", "").lower() not in str(f.get("value", "")).lower():
                rec.update(status="not_applicable", detail=f"applies only when {w['field']} contains '{w.get('contains')}'")
                return rec
        try:
            lv, lfx = self._eval(t["lhs"])
            rv, rfx = self._eval(t["rhs"])
        except FormulaError as e:
            rec.update(status="skipped", detail=f"inputs not available ({e.detail})")
            return rec
        names = set(lfx.names) | set(rfx.names)
        rec["fields"] = sorted(self._root_fields(names))
        diff = abs(lv - rv)
        if t.get("pct_tol") is not None:
            ok = rv != 0 and diff / abs(rv) * 100 <= Decimal(str(t["pct_tol"]))
            tol = f"{t['pct_tol']}%"
        else:
            ok = diff <= Decimal(str(t.get("abs_tol", 0)))
            tol = str(t.get("abs_tol", 0))
        rec.update(status="pass" if ok else "fail", lhs=jsonable(lv), rhs=jsonable(rv), diff=jsonable(diff),
                   detail=f"{fmt_indian(lv, 4)} vs {fmt_indian(rv, 4)} (difference {fmt_indian(diff, 4)}, tolerance {tol})")
        return rec

    def _root_fields(self, names) -> set[str]:
        out = set()
        for n in names:
            if n in self.mdefs:
                out |= self._root_fields(Formula(_prefix_expand(self.mdefs[n]["formula"], self.facts)).names)
            elif n in self.facts and self.facts[n].get("kind") in ("field", "override"):
                out.add(n)
        return out

    def _cross(self, c: dict) -> dict:
        rec = {"id": c["id"], "label": c["label"], "unit": c.get("unit", ""), "status": "skipped", "detail": ""}
        pm = c["primary"].get("metric")
        p = self.metrics.get(pm) if pm else None
        s = self.facts.get(c["secondary"].get("snapshot"))
        if not p or p["value"] is None or not s or s.get("value") is None:
            rec["detail"] = "one of the sources is not available"
            return rec
        pv, sv = to_decimal(p["value"]), to_decimal(s["value"])
        gap = pv - sv
        tol = Decimal(str(c.get("abs_tol", 0)))
        rec.update(primary=jsonable(pv), secondary=jsonable(sv), gap=jsonable(gap), tolerance=jsonable(tol))
        rec["candidates"] = [
            {"label": f"{c['primary'].get('label', pm)} (tier 1, computed)", "value": jsonable(pv.quantize(Decimal('0.01'))), "tier": 1,
             "source": "RHP-derived", "fields": sorted(self._root_fields([pm]))},
            {"label": f"{s.get('ref', {}).get('source', 'snapshot')} (tier {s.get('ref', {}).get('tier', 5)})", "value": jsonable(sv),
             "tier": s.get("ref", {}).get("tier", 5), "source": s.get("ref", {}).get("source"), "retrieved_at": s.get("ref", {}).get("retrieved_at")}]
        if abs(gap) <= tol:
            rec.update(status="agree", detail=f"gap {fmt_indian(gap, 3)} within tolerance {tol}")
            return rec
        rec["status"] = "conflict"
        note = ""
        for ex in c.get("explainers", []):
            try:
                ev, _ = self._eval(ex["formula"])
            except FormulaError:
                continue
            if abs(abs(gap) - abs(ev)) <= tol:
                txt = ex["text"]
                for name in re.findall(r"\{([a-z_]+)\}", txt):
                    txt = txt.replace("{" + name + "}", self.display(self._value(name), self.facts.get(name, {}).get("unit", "")))
                note = f"System note: the gap of ₹{fmt_indian(abs(gap), 3)} Cr is explained, within the ₹{tol} Cr tolerance, by {txt} = ₹{fmt_indian(ev, 3)} Cr."
                rec["explained_by"] = ex["formula"]
                break
        rec["detail"] = (f"{c['label']}: ₹{fmt_indian(pv, 2)} Cr (RHP-derived) vs ₹{fmt_indian(sv, 2)} Cr (snapshot); "
                         f"gap ₹{fmt_indian(abs(gap), 3)} Cr exceeds tolerance ₹{tol} Cr. " + note).strip()
        rec["note"] = note
        return rec

    def _signal(self, s: dict) -> dict:
        rec = {"id": s["id"], "severity": s.get("severity", "amber"), "fired": False, "text": "", "status": "ok"}
        try:
            v, fx = self._eval(s["when"])
        except FormulaError as e:
            rec.update(status="skipped", text=f"not evaluated: {e.detail}")
            return rec
        rec["fired"] = bool(v)
        if rec["fired"]:
            txt = s["text"]
            for raw in re.findall(r"\{([^{}]+)\}", txt):
                absol = raw.startswith("abs:")
                name = raw[4:] if absol else raw
                val = to_decimal(self.reg.constants[name]) if name in self.reg.constants else self._value(name)
                unit = self.metrics.get(name, {}).get("unit") or self.facts.get(name, {}).get("unit", "")
                if val is not None and absol:
                    val = abs(val)
                txt = txt.replace("{" + raw + "}", self.display(val, unit, bare=True) if val is not None else name)
            rec["text"] = txt
            rec["refs"] = sorted(fx.names)
        return rec

    @staticmethod
    def display(v, unit: str, bare: bool = False) -> str:
        d = to_decimal(v)
        if d is None:
            return "—"
        if unit in ("shares", "count", "lots") or (not unit and d == d.to_integral_value()):
            return fmt_indian(d, 0)
        if unit == "days":
            return fmt_indian(d, 0)
        s = fmt_indian(d, 2)
        if bare:
            return s
        return {"INR Cr": f"₹{s} Cr", "INR mn": f"₹{s} mn", "INR": f"₹{s}", "%": f"{s}%", "x": f"{s}×"}.get(unit, s)


def consts_dec(n, consts):
    return to_decimal(consts[n])


__all__ = ["CalcEngine", "Fact", "safe_float"]
