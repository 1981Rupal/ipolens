"""The IPOLens pipeline, event-sourced.

  extract(...)  M1 + M2 → an immutable Extraction artifact (reader outputs, routed pages, timings)
  compute(...)  M3 – M6 → a version snapshot = f(extraction, configuration, human decisions)

Source data is never overwritten. A reviewer's correction is a decision appended to the case;
every version is recomputed from the original extraction plus all decisions so far, so any past
version can be reproduced exactly, and the difference between two versions is always explainable
by the decisions between them.
"""
from __future__ import annotations

import copy
import datetime as dt
import decimal
import hashlib
import json
import time
from decimal import Decimal

from .calc.engine import CalcEngine, Fact
from .core.config import Registry, dumps, registry_summary
from .core.numbers import DEC_CTX, jsonable, to_decimal, values_equal
from .extract.consensus import gold_reader, merge
from .extract.listing import read_listing
from .extract.llm.adapters import LLMError
from .extract.llm_reader import LLMReader
from .extract.pattern import PatternReader
from .ingest.outline import read_outline
from .ingest.pdf import DocumentIndex
from .ingest.router import BM25Router
from .narrative.note import NoteBuilder
from .policy.engine import PolicyEngine, conclusion_gate
from .review.exceptions import build_exceptions
from .validate.evidence import check_snapshots, parse_ts, validate_fields

MODES = ("pattern", "pattern+llm", "llm", "gold")


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def extract(reg: Registry, doc: DocumentIndex, mode: str = "pattern", adapter=None, progress=None) -> dict:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    t0 = time.time()
    timings = {}
    router = BM25Router(doc)
    timings["route_index_ms"] = int((time.time() - t0) * 1000)
    readers: dict[str, dict] = {}
    peers: list = []
    llm_log: list = []
    llm_status = {"state": "off", "detail": ""}
    if mode == "gold":
        readers["gold"] = gold_reader(reg, doc)
        pr = PatternReader(reg, doc, router)
        pr.read(keys=["__none__"])
        peers, _ = pr.read_peers()
    if mode in ("pattern", "pattern+llm"):
        t = time.time()
        pr = PatternReader(reg, doc, router)
        readers["pattern"] = pr.read()
        peers = pr.peers
        timings["pattern_reader_ms"] = int((time.time() - t) * 1000)
    if mode in ("pattern+llm", "llm"):
        if adapter is None:
            raise ValueError("an LLM adapter is required for this mode")
        t = time.time()
        lr = LLMReader(reg, doc, adapter, router)
        try:
            readers["llm"] = lr.read(progress=progress)
            llm_status = lr.status
        except LLMError as e:
            if mode == "llm":
                raise                       # nothing to fall back on
            llm_status = {"state": "degraded", "detail": f"LLM reader not used: {e}"[:600]}
        llm_log = lr.log
        timings["llm_reader_ms"] = int((time.time() - t) * 1000)
    t = time.time()
    outlines = {k: read_outline(doc, spec) for k, spec in reg.outlines.items()}
    timings["outline_reader_ms"] = int((time.time() - t) * 1000)
    listing = read_listing(doc)
    merged = merge(readers)
    timings["extract_total_ms"] = int((time.time() - t0) * 1000)
    return {"mode": mode, "model": getattr(adapter, "name", None), "readers": readers, "merged": merged, "outlines": outlines,
            "listing": listing, "llm_status": llm_status,
            "peers": peers, "llm_log": llm_log, "llm_calls": getattr(adapter, "calls", []), "timings": timings,
            "document": doc.record.__dict__, "registry": registry_summary(reg), "at": now_utc().isoformat(timespec="seconds")}


# ---------------------------------------------------------------------------------- decisions
def _decision_index(decisions: list[dict]) -> dict:
    """Latest decision per exception wins; earlier ones stay in the audit trail."""
    res, field_ov, snap_ov, inputs, pol_ov, met_ov, na, approvals, final = {}, {}, {}, {}, {}, {}, set(), {}, None
    for d in decisions:
        kind = d.get("kind", "resolve")
        if kind == "approve_section":
            approvals.setdefault(d["section"], []).append(d)
            continue
        if kind == "final_approve":
            final = d
            continue
        if kind == "revoke_final":
            final = None
            continue
        if kind != "resolve":
            continue
        xid, act = d["exception_id"], d["action"]
        res[xid] = d
        if act in ("correct", "accept", "choose") and d.get("field"):
            field_ov[d["field"]] = d
        if act == "not_applicable" and d.get("field"):
            na.add(d["field"])
        if act == "choose" and d.get("metric"):
            met_ov[d["metric"]] = d
        if act == "update_snapshot" and d.get("snapshot"):
            snap_ov[d["snapshot"]] = d
        if act == "supply_input" and isinstance(d.get("value"), dict):
            for k, v in d["value"].items():
                inputs[k] = {"value": v, "actor": d["actor"], "at": d["at"], "reason": d["reason"]}
        if act == "set_outcome":
            pol_ov[xid] = {"outcome": d["value"], "actor": d["actor"], "role": d.get("role"), "reason": d["reason"]}
    return {"resolutions": res, "field_ov": field_ov, "snap_ov": snap_ov, "inputs": inputs, "pol_ov": pol_ov,
            "met_ov": met_ov, "na": na, "approvals": approvals, "final": final}


def _facts(reg: Registry, fields: dict, snapshots: list[dict], inputs: dict) -> dict[str, Fact]:
    F: dict[str, Fact] = {}
    for k, f in fields.items():
        if f["status"] == "not_applicable":
            continue
        locked = f["status"] == "conflict"
        if f.get("value") is None and not locked:
            continue
        F[k] = Fact(key=k, value=f.get("value"), unit=f["unit"], period=f.get("period", "-"),
                    kind="override" if f.get("override") else "field", locked=locked, dynamic=bool(f.get("dynamic")),
                    verified=f["status"] in ("verified", "corrected", "accepted"),
                    ref={"pdf_page": f.get("pdf_page"), "rhp_page": f.get("rhp_page"), "excerpt": f.get("excerpt"), "doc_id": f.get("doc_id")})
    for s in snapshots:
        if s["key"] in F:       # an RHP value always outranks a snapshot of the same key
            continue
        F[s["key"]] = Fact(key=s["key"], value=jsonable(to_decimal(s["value"])) if s.get("unit") not in ("text", "date") else s["value"], unit=s.get("unit"),
                           period="-", kind="snapshot", verified=s["freshness"] == "fresh",
                           ref={"source": s.get("source"), "tier": s.get("tier"), "url": s.get("url"), "retrieved_at": s.get("retrieved_at"), "freshness": s["freshness"]})
    for k, v in inputs.items():
        if v.get("value") is None:
            continue
        F[k] = Fact(key=k, value=jsonable(to_decimal(v["value"])), unit="INR Cr", period="-", kind="input", verified=True,
                    ref={"source": v.get("source", "bank input"), "actor": v.get("actor")})
    for k, v in reg.policy.get("parameters", {}).items():
        d = to_decimal(v) if not isinstance(v, str) or v.replace(".", "").isdigit() else None
        if d is not None:
            F["pol_" + k] = Fact(key="pol_" + k, value=jsonable(d), unit="", kind="policy", verified=True, period="-",
                                 ref={"source": f"policy {reg.policy['policy_id']}-{reg.policy['version']}"})
    return F


def compute(reg: Registry, doc: DocumentIndex | None, extraction: dict, decisions: list[dict], *, version: int = 1,
            at: dt.datetime | None = None, adapter=None, actor_roles: dict | None = None) -> dict:
    with decimal.localcontext(DEC_CTX):
        return _compute(reg, doc, extraction, decisions, version=version, at=at, adapter=adapter)


def _compute(reg, doc, extraction, decisions, *, version, at, adapter) -> dict:
    t0 = time.time()
    at = at or now_utc()
    D = _decision_index(decisions)

    # ---- M3: fields, evidence, human overrides
    fields = copy.deepcopy(extraction["merged"])
    validate_fields(fields, doc)
    for k, d in D["field_ov"].items():
        f = fields.get(k)
        if not f:
            continue
        f["original"] = {"value": f.get("value"), "status": f["status"], "pdf_page": f.get("pdf_page")}
        newv = d.get("value") if d["action"] != "accept" else f.get("value")
        if f["unit"] not in ("text", "date") and newv is not None:
            newv = jsonable(to_decimal(newv))
        f["value"] = newv
        if d.get("pdf_page"):
            f["pdf_page"] = int(d["pdf_page"])
            f["rhp_page"] = doc.printed(f["pdf_page"]) if doc else None
        f["status"] = "accepted" if d["action"] == "accept" else "corrected"
        f["override"] = {"by": d["actor"], "at": d["at"], "reason": d["reason"], "action": d["action"]}
        f["confidence"] = "reviewer"
    for k in D["na"]:
        if k in fields:
            fields[k]["status"] = "not_applicable"

    # ---- snapshots and inputs
    snaps = []
    for s in reg.snapshots:
        s2 = dict(s)
        ov = D["snap_ov"].get(s["key"])
        if ov:
            s2.update(value=ov["value"].get("value", s["value"]) if isinstance(ov.get("value"), dict) else ov.get("value", s["value"]),
                      retrieved_at=(ov["value"] or {}).get("retrieved_at") if isinstance(ov.get("value"), dict) else at.isoformat(),
                      source=f"{(ov['value'] or {}).get('source', 'reviewer refresh') if isinstance(ov.get('value'), dict) else 'reviewer refresh'} (by {ov['actor']})")
        snaps.append(s2)
    cat = reg.sources.get("snapshot_catalogue", {})
    for key, ov in D["snap_ov"].items():          # snapshots supplied by a reviewer for a new case
        if any(s["key"] == key for s in snaps) or not isinstance(ov.get("value"), dict):
            continue
        v = ov["value"]
        meta = cat.get(key, {"label": key, "unit": "", "kind": "default"})
        snaps.append({"key": key, "label": meta["label"], "value": v.get("value"), "unit": meta["unit"], "kind": meta["kind"], "tier": int(v.get("tier", 5)),
                      "source": f"{v.get('source', 'reviewer entry')} (entered by {ov['actor']})", "url": v.get("url"), "retrieved_at": v.get("retrieved_at")})
    as_of, as_of_basis = appraisal_as_of(reg, at)
    snapshots = check_snapshots(reg, snaps, at, as_of)
    inputs = {k: {"value": v, "source": "case configuration"} for k, v in (reg.case.get("bank_inputs") or {}).items()}
    inputs.update(D["inputs"])

    # ---- M4: calculations (two passes: tie-out failures demote their fields)
    eng = CalcEngine(reg)
    met_ov = {m: {"value": d["value"], "source": d.get("source", "reviewer choice")} for m, d in D["met_ov"].items()
              if d.get("value") is not None}
    facts = _facts(reg, fields, snapshots, inputs)
    calc = eng.run(facts, met_ov)
    demoted = []
    for t in calc["tie_outs"]:
        if t["status"] == "fail" and ("TIE-" + t["id"]) not in D["resolutions"]:
            for k in t.get("fields", []):
                f = fields.get(k)
                if f and f["status"] == "verified":
                    f["status"] = "review"
                    f["confidence"] = "medium"
                    f.setdefault("checks", []).append({"id": "tie_out", "ok": False, "text": f"tie-out failed: {t['label']}"})
                    demoted.append(k)
    if demoted:
        facts = _facts(reg, fields, snapshots, inputs)
        calc = eng.run(facts, met_ov)
    t_calc = time.time()

    # ---- M5: policy
    policy = PolicyEngine(reg).run(facts, calc["metrics"], inputs, D["pol_ov"])
    if "PVER" in D["resolutions"]:
        policy["uncertain_acknowledged"] = {k: D["resolutions"]["PVER"][k] for k in ("actor", "reason", "at")}

    def exceptions_with(guard):
        X = build_exceptions(reg, fields, snapshots, calc, policy, extraction.get("document"), guard, D["resolutions"])
        return X

    X = exceptions_with([])
    gate = conclusion_gate(X, policy)

    # ---- M6: note (AI narrative only if an adapter is configured)
    final = D["final"]
    narr: dict = {}                     # AI paragraphs are requested once per version, even if the note is rebuilt
    listing = extraction.get("listing")
    nb = NoteBuilder(reg, facts, calc, policy, X, extraction.get("outlines", {}), extraction.get("peers", []), gate, None,
                     adapter=adapter, narrative_cache=narr, listing=listing)
    note = nb.build()
    if note["guard"]:
        X = exceptions_with(note["guard"])
        gate = conclusion_gate(X, policy)
        nb = NoteBuilder(reg, facts, calc, policy, X, extraction.get("outlines", {}), extraction.get("peers", []), gate, None,
                         adapter=adapter, narrative_cache=narr, listing=listing)
        note = nb.build()
    llm_status = dict(extraction.get("llm_status") or {"state": "off" if extraction["mode"] in ("pattern", "gold") else "ok", "detail": ""})
    if nb.ai_status.get("state") == "degraded":
        llm_status["state"] = "degraded"
        llm_status["detail"] = "; ".join(x for x in (llm_status.get("detail"), nb.ai_status["detail"]) if x)
    llm_status["narrative"] = nb.ai_status

    # ---- approvals are content-addressed: valid only while the section is unchanged
    body_fp = hashlib.sha256("".join(s["fingerprint"] for s in note["sections"] if s["id"] != "recommendation").encode()).hexdigest()[:16]
    for s in note["sections"]:
        hist = D["approvals"].get(s["id"], [])
        last = hist[-1] if hist else None
        if s["human_only"]:
            s["approval"] = {"state": "approved" if final and final.get("note_fingerprint") == body_fp else "awaiting approver"}
        elif last and last.get("fingerprint") == s["fingerprint"]:
            s["approval"] = {"state": "approved", "by": last["actor"], "at": last["at"]}
        elif last:
            s["approval"] = {"state": "changed_since_approval", "by": last["actor"], "at": last["at"], "approved_fingerprint": last.get("fingerprint")}
        else:
            s["approval"] = {"state": "pending"}
    approval = None
    if final:
        approval = dict(final)
        approval["valid"] = final.get("note_fingerprint") == body_fp
        if approval["valid"]:
            fv = final.get("value") or {}
            nb2 = NoteBuilder(reg, facts, calc, policy, X, extraction.get("outlines", {}), extraction.get("peers", []), gate,
                              {"recommendation": fv.get("recommendation"), "amount": fv.get("amount"),
                               "conditions": fv.get("conditions"), "actor": final["actor"], "at": final["at"], "note_fingerprint": body_fp})
            reco = nb2.s_reco()
            for s in note["sections"]:
                if s["id"] == "recommendation":
                    s["lines"] = reco["lines"]
            note["decision"] = decision_block(final, policy, gate, body_fp)

    # ---- summary
    fl = list(fields.values())
    gold = _gold_score(reg, fields) if extraction["mode"] != "gold" else None
    status_counts = {}
    for f in fl:
        status_counts[f["status"]] = status_counts.get(f["status"], 0) + 1
    msum = {}
    for m in calc["metrics"].values():
        msum[m["status"]] = msum.get(m["status"], 0) + 1
    open_x = [x for x in X if x["state"] == "open"]
    secs = [s for s in note["sections"] if not s["human_only"]]
    case_state = ("approved" if approval and approval["valid"] else
                  "ready" if gate["state"] != "withheld" else "in_review")
    summary = {
        "fields_total": len(fl), "fields_by_status": status_counts,
        "fields_verified": sum(1 for f in fl if f["status"] in ("verified", "corrected", "accepted")),
        "critical_total": sum(1 for f in fl if f.get("critical")),
        "critical_verified": sum(1 for f in fl if f.get("critical") and f["status"] in ("verified", "corrected", "accepted")),
        "metrics_total": len(calc["metrics"]), "metrics_by_status": msum,
        "metrics_computed": sum(v for k, v in msum.items() if k in ("ok", "provisional", "flagged", "reviewer_override")),
        "tie_outs": {s: sum(1 for t in calc["tie_outs"] if t["status"] == s) for s in ("pass", "fail", "skipped", "not_applicable")},
        "policy": {s: sum(1 for r in policy["rules"] if r["status"] == s) for s in {r["status"] for r in policy["rules"]}},
        "policy_cleared": sum(1 for r in policy["rules"] if r["status"] in ("pass", "monitor", "conditional", "not_applicable")),
        "policy_total": len(policy["rules"]),
        "exceptions_open": len(open_x), "exceptions_open_high": sum(1 for x in open_x if x["severity"] == "high"),
        "exceptions_total": len(X),
        "sections_populated_pct": round(100 * sum(1 for s in secs if s["populated"]) / max(1, len(secs)), 1),
        "sections_approved": sum(1 for s in secs if s["approval"]["state"] == "approved"), "sections_total": len(secs),
        "gold": gold, "conclusion": gate["state"], "case_state": case_state,
    }
    timings = dict(extraction.get("timings", {}))
    timings["compute_ms"] = int((time.time() - t0) * 1000)
    timings["calc_ms"] = int((t_calc - t0) * 1000)
    snap = {
        "version": version, "computed_at": at.isoformat(timespec="seconds"), "case_id": reg.case["case_id"],
        "issuer": reg.case.get("issuer"), "board": reg.board, "mode": extraction["mode"], "model": extraction.get("model"),
        "registry": registry_summary(reg), "document": extraction.get("document"),
        "fields": fields, "snapshots": snapshots, "inputs": inputs, "metrics": calc["metrics"], "tie_outs": calc["tie_outs"],
        "cross_source": calc["cross_source"], "signals": calc["signals"], "policy": policy, "exceptions": X, "gate": gate,
        "note": note, "note_fingerprint": body_fp, "approval": approval, "peers": extraction.get("peers", []),
        "outlines": extraction.get("outlines", {}), "summary": summary, "timings": timings,
        "decision_count": len(decisions), "llm_log": extraction.get("llm_log", []),
        "llm_status": llm_status, "as_of": as_of.isoformat(timespec="seconds"), "as_of_basis": as_of_basis,
        "listing": listing,
    }
    snap["snapshot_sha256"] = hashlib.sha256(dumps({k: v for k, v in snap.items() if k not in ("computed_at", "timings")}).encode()).hexdigest()
    return snap


def appraisal_as_of(reg: Registry, at: dt.datetime) -> tuple[dt.datetime, str]:
    """The date the appraisal is made 'as of'. case.yaml `appraisal_as_of` pins it (a reproducible demo or
    a back-dated review); otherwise it is the run time. Snapshot staleness is measured at this date."""
    v = reg.case.get("appraisal_as_of")
    if v:
        ts, _ = parse_ts(v if isinstance(v, (str, dt.date)) else str(v))
        if ts is not None:
            return ts, "case.yaml appraisal_as_of"
    return at, "run time"


def decision_block(final: dict, policy: dict, gate: dict, body_fp: str) -> dict:
    """What was decided, shown first in the note once the approval is valid."""
    fv = final.get("value") or {}
    tally: dict[str, int] = {}
    for r in policy["rules"]:
        tally[r["status"]] = tally.get(r["status"], 0) + 1
    ltally: dict[str, int] = {}
    for l in policy["limits"]:
        ltally[l["status"]] = ltally.get(l["status"], 0) + 1
    return {"outcome": fv.get("outcome"), "recommendation": fv.get("recommendation"), "amount": fv.get("amount"),
            "conditions": fv.get("conditions"), "deviation_ref": fv.get("deviation_ref") or final.get("deviation_ref"),
            "approver": final.get("actor"), "role": final.get("role"), "at": final.get("at"),
            "policy_tally": tally, "limits_tally": ltally, "breaches": list(gate.get("breaches") or []),
            "policy_version": policy.get("version"), "draft_policy": bool(gate.get("draft_policy")),
            "note_fingerprint": body_fp}


def _gold_score(reg: Registry, fields: dict) -> dict | None:
    path = reg.case_dir / reg.case.get("gold", "gold.json")
    if not path.exists():
        return None
    gold = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for g in gold:
        f = fields.get(g["key"])
        val = f.get("value") if f else None
        ok = f is not None and values_equal(val, g["value"], g.get("unit", "text"), (reg.fields.get(g["key"]) or {}).get("list"))
        rows.append({"key": g["key"], "critical": bool(g.get("critical")), "match": ok,
                     "page_match": bool(f) and f.get("pdf_page") == g.get("pdf_page")})
    n = len(rows)
    crit = [r for r in rows if r["critical"]]
    return {"fields": n, "matched": sum(r["match"] for r in rows), "accuracy_pct": round(100 * sum(r["match"] for r in rows) / max(1, n), 2),
            "critical": len(crit), "critical_matched": sum(r["match"] for r in crit),
            "critical_accuracy_pct": round(100 * sum(r["match"] for r in crit) / max(1, len(crit)), 2),
            "page_match_pct": round(100 * sum(r["page_match"] for r in rows) / max(1, n), 2),
            "mismatches": [r["key"] for r in rows if not r["match"]]}
