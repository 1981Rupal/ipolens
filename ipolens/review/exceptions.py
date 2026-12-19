"""Exceptions: everything a person must look at, with stable IDs so decisions survive re-runs.

Each exception lists the actions a reviewer may take and the permission needed to take them
(`requires`). The allowed actions are deliberately narrow: a policy breach can be acknowledged but
not turned into a pass; a source conflict can only be resolved by choosing a candidate (with a
reason); nothing can be resolved without a reason.

A decision resolves an exception only while the exception still has the type it had when the
decision was taken. An input that was "missing" and is then supplied can turn into a breach: the
breach is a new item (``BR-<rule>``) that needs its own acknowledgement by a reviewer or approver,
and is never shown as resolved by the person who typed the input.
"""
from __future__ import annotations

from ..core.numbers import fmt_indian

ACTIONS = {
    "missing": ["correct", "not_applicable"],
    "low_confidence": ["accept", "correct"],
    "reader_disagreement": ["choose", "correct"],
    "reviewer_challenge": ["correct", "accept"],
    "source_conflict": ["choose"],
    "tie_out": ["acknowledge", "correct"],
    "stale_data": ["acknowledge", "update_snapshot"],
    "missing_snapshot": ["update_snapshot"],
    "timestamp_precision": ["acknowledge"],
    "calc": ["acknowledge"],
    "calc_blocked": ["acknowledge"],
    "policy_review": ["set_outcome"],
    "policy_pending": ["supply_input", "correct"],
    "policy_breach": ["acknowledge"],
    "limit_pending": ["supply_input"],
    "policy_version": ["acknowledge"],
    "ocr": ["acknowledge"],
    "narrative": ["acknowledge"],
}
# Permission needed to act on an exception, by type. Everything else needs `exception.resolve`.
REQUIRES = {
    "policy_review": "judgement.record",
    "policy_version": "judgement.record",
    "policy_breach": "breach.acknowledge",
}
JUDGEMENT_PERMS = {"judgement.record", "breach.acknowledge"}
SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
USABLE = {"ok", "provisional", "flagged", "reviewer_override"}


def requires(type_: str | None) -> str:
    return REQUIRES.get(type_ or "", "exception.resolve")


def is_judgement(type_: str | None) -> bool:
    return requires(type_) in JUDGEMENT_PERMS


def blocked_roots(metrics: dict, mid: str, seen: set | None = None) -> list[str]:
    """Root inputs (fields, snapshots, bank inputs) whose absence blocks a metric, following the
    metric dependency chain, so a reviewer sees one cause instead of a cascade."""
    seen = seen if seen is not None else set()
    if mid in seen or mid not in metrics:
        return []
    seen.add(mid)
    roots: list[str] = []
    for inp in metrics[mid].get("inputs", []):
        if inp.get("kind") == "constant":
            continue
        if inp.get("kind") == "metric":
            if inp.get("status") not in USABLE:
                roots += blocked_roots(metrics, inp["name"], seen)
        elif inp.get("value") is None:
            roots.append(inp["name"])
    return sorted(set(roots))


def _resolution_for(x: dict, r: dict | None) -> dict | None:
    """A decision applies only to the exception type it was taken on (and a challenge is not a resolution)."""
    if not r or r.get("action") == "challenge":
        return None
    t = (r.get("exception") or {}).get("type")
    if t is not None and t != x["type"]:
        return None
    return r


def build_exceptions(reg, fields: dict, snapshots: list[dict], calc: dict, policy: dict, doc_record: dict | None,
                     narrative_guard: list[dict], resolutions: dict[str, dict]) -> list[dict]:
    X: list[dict] = []

    def add(id_, type_, severity, title, detail, **extra):
        X.append({"id": id_, "type": type_, "severity": severity, "title": title, "detail": detail,
                  "actions": list(ACTIONS[type_]), "requires": requires(type_), **extra})

    for f in fields.values():
        if f.get("override"):
            continue
        crit = f.get("critical")
        if f["status"] == "missing":
            add("FLD-" + f["key"], "missing", "high" if crit else "medium", f"Missing: {f['label']}",
                "Not found on the routed pages. Enter the value with its page, or mark it not applicable. The system never fills it in.",
                field=f["key"], unit=f["unit"])
        elif f["status"] == "conflict":
            add("RDR-" + f["key"], "reader_disagreement", "high" if crit else "medium", f"Readers disagree: {f['label']}",
                "The code reader and the LLM reader returned different values. The field is locked until you choose.",
                field=f["key"], unit=f["unit"], candidates=f.get("candidates", []))
        elif f["status"] == "review":
            failed = [c["text"] for c in f.get("checks", []) if c.get("ok") is False]
            add("FLD-" + f["key"], "low_confidence", "high" if crit else "medium", f"Needs review: {f['label']}",
                f"Extracted {f.get('value')} ({f['unit']}) from PDF p.{f.get('pdf_page')} · " + "; ".join(failed or ["low confidence"]),
                field=f["key"], unit=f["unit"], value=f.get("value"))

    for t in calc["tie_outs"]:
        if t["status"] == "fail":
            add("TIE-" + t["id"], "tie_out", "high", f"Tie-out failed: {t['label']}",
                t["detail"] + ". One of the inputs is probably mis-extracted; the fields involved are back in review.", fields=t.get("fields", []))

    for c in calc["cross_source"]:
        if c["status"] == "conflict":
            add("CNF-" + c["id"], "source_conflict", "high", f"Conflicting value: {c['label']}", c["detail"],
                candidates=c["candidates"], unit=c.get("unit"), note=c.get("note", ""))

    crit_kinds = {"price_band", "anchor"}
    date_only = []
    for s in snapshots:
        if s["freshness"] in ("stale", "future", "unknown"):
            add("STL-" + s["key"], "stale_data", "high" if s.get("kind") in crit_kinds else "medium",
                f"{'Stale' if s['freshness'] == 'stale' else 'Unverifiable timestamp on'} market data: {s['label']}",
                f"Retrieved {s.get('retrieved_at')} ({s.get('age_hours')} h ago; limit {s['max_age_hours']} h) from {s.get('source')}. Refresh the snapshot or acknowledge.",
                snapshot=s["key"])
        if s.get("retrieved_precision") == "date":
            date_only.append(s["label"])
    have = {s["key"] for s in snapshots}
    for key, meta in (reg.sources.get("snapshot_catalogue") or {}).items():
        if meta.get("required") and key not in have and key not in fields:
            add("SNP-" + key, "missing_snapshot", "high", f"Market input missing: {meta['label']}",
                "Not in the RHP (it is fixed later by advertisement). Enter it with its source, URL and retrieval time.", snapshot=key, unit=meta["unit"])
    if date_only:
        add("SNP-TIMESTAMP", "timestamp_precision", "medium", "Snapshot retrieval time not recorded",
            f"{len(date_only)} snapshot(s) carry a retrieval date but no time: {', '.join(date_only)}. Changeable market data should carry a full timestamp.")

    catalogue = reg.sources.get("snapshot_catalogue") or {}
    for m in calc["metrics"].values():
        if m["status"] == "blocked":
            roots = blocked_roots(calc["metrics"], m["id"])
            add("MET-" + m["id"], "calc_blocked", "medium", f"Calculation blocked: {m['label']}", m.get("detail", ""), metric=m["id"],
                blocked_by=roots)
            snap_roots = [k for k in roots if k in catalogue]
            if snap_roots:                      # the missing input is a market input: it can be entered here
                X[-1]["actions"].append("update_snapshot")
                X[-1]["snapshots"] = snap_roots
                X[-1]["snapshot"] = snap_roots[0]
                X[-1]["unit"] = catalogue[snap_roots[0]].get("unit")
        elif m["status"] in ("not_meaningful", "division_by_zero", "non_comparable", "unit_mismatch", "error", "flagged"):
            add("MET-" + m["id"], "calc", "medium", f"Calculation {m['status'].replace('_', ' ')}: {m['label']}", m.get("detail", ""), metric=m["id"])

    for r in policy["rules"]:
        if r["status"] == "manual_review" and not r.get("reviewed"):
            add("POL-" + r["id"], "policy_review", "high", f"Policy needs judgement: {r['label']}", r["detail"], policy=r["id"],
                outcomes=["pass", "conditional", "fail"])
        elif r["status"] == "pending":
            add("POL-" + r["id"], "policy_pending", "high", f"Policy input missing: {r['label']}", r["detail"], policy=r["id"],
                needs_input=r.get("needs_input"), field=(r.get("inputs") or [None])[0] if r["type"] == "rating_floor" else None)
        elif r["status"] == "fail":
            add("BR-" + r["id"], "policy_breach", "high", f"Policy breach: {r['label']}", f"{r['actual']} · {r['detail']}", policy=r["id"])
    for l in policy["limits"]:
        if l["status"] == "pending":
            add("LIM-" + l["id"], "limit_pending", "high", f"Limit input missing: {l['label']}", l["detail"], needs_input=l.get("needs_input"))
        elif l["status"] == "fail":
            add("BR-" + l["id"], "policy_breach", "high", f"Limit breach: {l['label']}", l["detail"], limit=l["id"])
    if policy.get("uncertain"):
        add("PVER", "policy_version", "high", "Policy version uncertain", "; ".join(policy["uncertain"]) +
            ". The system will not support a conclusion until a reviewer confirms the version and thresholds in use.")

    if doc_record and doc_record.get("needs_ocr_unavailable"):
        pages = doc_record["needs_ocr_unavailable"]
        add("OCR", "ocr", "low", f"{len(pages)} page(s) have no text layer and no OCR engine",
            f"PDF pages {', '.join(map(str, pages))} are image-only. None of them was cited for a field. Install Tesseract (included in the Docker image) to read them.")

    for g in narrative_guard:
        add("NAR-" + g["section"], "narrative", "high", f"AI text contains unsupported numbers ({g['section']})",
            "Blocked numbers: " + ", ".join(g["numbers"]) + ". They match no verified fact or calculation.")

    # a reviewer's challenge of a value the system had accepted (Task 6: correct values with a reason)
    for rid, r in resolutions.items():
        if r.get("action") == "challenge" and r.get("field") in fields:
            f = fields[r["field"]]
            add(rid, "reviewer_challenge", "high", f"Challenged by {r.get('actor')}: {f['label']}",
                f"Value {f.get('value')} ({f['unit']}) from PDF p.{f.get('pdf_page')} challenged: {r.get('reason')}. "
                "Correct it with its page, or accept it as extracted, with a reason.",
                field=f["key"], unit=f["unit"], value=f.get("value"), challenge={k: r.get(k) for k in ("actor", "role", "at", "reason")})

    ids = set()
    for x in X:
        r = _resolution_for(x, resolutions.get(x["id"]))
        x["state"] = "resolved" if r else "open"
        x["resolution"] = r
        ids.add(x["id"])
    # exceptions whose cause disappeared because a person resolved them stay visible, as resolved
    for rid, r in resolutions.items():
        if rid not in ids and r.get("exception") and r.get("action") != "challenge":
            e = r["exception"]
            X.append({"id": rid, "type": e.get("type"), "severity": e.get("severity", "medium"), "title": e.get("title", rid),
                      "detail": e.get("detail", ""), "actions": [], "requires": requires(e.get("type")), "state": "resolved", "resolution": r})
    X.sort(key=lambda x: (x["state"] != "open", SEV_ORDER[x["severity"]], x["id"]))
    return X
