"""Masking: personal data before any text leaves the deterministic core, and bank-internal data
before it reaches a user without the clearance to see it.

1. PII. RHPs are public, but they still contain personal identifiers (PAN, e-mail, phone numbers of
   company secretaries and lead-manager contacts). None of it is needed to extract financial fields,
   so it is masked before text is sent to any LLM (data minimisation). Financial figures are never
   touched: the patterns only match identifier shapes.

2. Bank-internal data, by lineage. The proposed bid, CME exposures and limits (`kind: input`) and the
   Investment Policy parameters (`pol_*`) are confidential. For users below `confidential`, the
   snapshot hides every value *derived* from them, not just the inputs themselves: metrics computed
   from them, the actual/detail text of policy rules and limits that use them, note lines and tables
   built from them, and the values people supplied when resolving exceptions. Structure, labels,
   statuses and fingerprints stay visible, so the viewer can see that a value exists and whether a
   check passed without seeing the bank's position.
"""
from __future__ import annotations

import copy
import re

MASK = "■■■"
# audit events whose before/after/meta carry bank-internal amounts
MASKED_AUDIT_ACTIONS = {"exception_supply_input", "input_updated", "final_approval"}

_PATTERNS = [
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("AADHAAR", re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("PHONE", re.compile(r"(?:\+91[\s-]?)\d{2,5}[\s-]?\d{3,5}[\s-]?\d{3,5}(?:\s*/\s*\d{3,5})?")),
    ("DIN", re.compile(r"\bDIN[:\s]+\d{8}\b", re.I)),
]


def mask_pii(text: str) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for label, rx in _PATTERNS:
        text, n = rx.subn(f"[{label}]", text)
        if n:
            counts[label] = counts.get(label, 0) + n
    return text, counts


def mask_value(v, clearance_ok: bool):
    """Values from documents above the viewer's clearance are replaced, not dropped, so the
    reviewer can see that a value exists without seeing it."""
    return v if clearance_ok else "■■■ (restricted)"


# ---------------------------------------------------------------------------- lineage
def sensitive_keys(snap: dict) -> set[str]:
    """Input keys, policy parameters and every metric that depends on them (transitively)."""
    roots = set((snap.get("inputs") or {}).keys())
    metrics = snap.get("metrics") or {}
    sens = set(roots)
    changed = True
    while changed:
        changed = False
        for mid, m in metrics.items():
            if mid in sens:
                continue
            for inp in m.get("inputs", []):
                n = inp.get("name") or ""
                if n in sens or n.startswith("pol_") or inp.get("kind") in ("input", "policy"):
                    sens.add(mid)
                    changed = True
                    break
    return sens


def _ref_sensitive(ref: dict, sens: set[str]) -> bool:
    if not isinstance(ref, dict):
        return False
    t, k = ref.get("type"), ref.get("key")
    if t in ("input", "limit"):
        return True
    return bool(k) and (k in sens or str(k).startswith("pol_"))


def mask_snapshot(snap: dict) -> dict:
    s = copy.deepcopy(snap)
    sens = sensitive_keys(s)
    for v in (s.get("inputs") or {}).values():
        if v.get("value") is not None:
            v["value"] = MASK
    for mid, m in (s.get("metrics") or {}).items():
        if mid in sens:
            for k in ("value", "value_display", "computed_value", "detail"):
                if m.get(k) not in (None, ""):
                    m[k] = MASK
            for inp in m.get("inputs", []):
                if inp.get("kind") != "constant" and inp.get("value") is not None:
                    inp["value"] = MASK
    pol = s.get("policy") or {}
    sens_rules = set()
    for r in pol.get("rules", []):
        if any(i in sens or str(i).startswith("pol_") for i in r.get("inputs", [])) or r.get("needs_input"):
            sens_rules.add(r["id"])
            for k in ("actual", "detail", "utilisation_pct", "headroom"):
                if r.get(k) not in (None, ""):
                    r[k] = MASK
    for l in pol.get("limits", []):
        sens_rules.add(l["id"])
        for k in ("limit", "used", "proposed", "after", "headroom", "utilisation_pct", "detail"):
            if l.get(k) not in (None, ""):
                l[k] = MASK
    sens_x = set()
    for x in s.get("exceptions", []):
        ref = x.get("policy") or x.get("limit") or x["id"].split("-", 1)[-1]
        res = x.get("resolution") or {}
        if (ref in sens_rules or x.get("metric") in sens or x["type"] in ("limit_pending", "policy_pending")
                or res.get("action") in ("supply_input",)):
            sens_x.add(x["id"])
            if x["type"] in ("policy_breach", "calc", "calc_blocked"):
                x["detail"] = MASK
            if res:
                res = x["resolution"] = dict(res)
                for k in ("value", "payload"):
                    if k in res:
                        res[k] = MASK
                if isinstance(res.get("exception"), dict):
                    res["exception"] = dict(res["exception"], detail=MASK)
    note = s.get("note") or {}
    for sec in note.get("sections", []):
        for line in sec.get("lines", []):
            if any(_ref_sensitive(r, sens) for r in line.get("refs", [])) or (sec.get("id") == "recommendation" and line.get("label") == "Proposed amount"):
                line["text"] = MASK
        for t in sec.get("tables", []):
            title = t.get("title") or ""
            for row in t.get("rows", []):
                if title.startswith("Limits"):
                    for i in range(1, min(len(row), 6)):
                        row[i] = MASK
                elif title.startswith("Investment Policy"):
                    rule = next((r for r in pol.get("rules", []) if r.get("label") == row[0]), None)
                    if rule and rule["id"] in sens_rules and len(row) > 3:
                        row[3] = MASK
                elif title.startswith("Exception register") and row and row[0] in sens_x and len(row) > 4:
                    row[4] = MASK
    if isinstance(note.get("decision"), dict) and note["decision"].get("amount") not in (None, ""):
        note["decision"]["amount"] = MASK
    appr = s.get("approval")
    if isinstance(appr, dict) and isinstance(appr.get("value"), dict) and appr["value"].get("amount") not in (None, ""):
        appr["value"] = dict(appr["value"], amount=MASK)
    s["masked"] = True
    return s
