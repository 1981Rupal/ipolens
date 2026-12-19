"""M3 · Evidence validation and snapshot staleness.

A value is `verified` only when:
  1. its excerpt is found on the cited page of the registered document, and
  2. the value itself appears inside that excerpt,
  3. and no context check failed (table header/period mapping, unit marker, mentions agree,
     reader agreement).
Confidence is a transparent score built from those checks; every check is listed on the record so
the reviewer sees why a field is high, medium or low.
"""
from __future__ import annotations

import datetime as dt
import re

from ..core.config import Registry
from ..core.numbers import norm_ws, value_in_text
from ..ingest.pdf import DocumentIndex


def excerpt_on_page(excerpt: str, page_text: str) -> bool | None:
    """The whole excerpt, whitespace-insensitive, must be on the page. (An earlier version accepted
    an 80-character window from either end, which let an invented tail ride on a verbatim head.)"""
    ex = norm_ws(excerpt)
    if not ex:
        return None
    return ex in norm_ws(page_text)


def value_evidenced(f: dict) -> bool:
    """The 'value is inside its excerpt' check. A classified value (e.g. offer type) is not a quote:
    its evidence is the classification rule matching the excerpt."""
    rx = f.get("evidence_regex")
    if rx:
        return bool(re.search(rx, re.sub(r"\s+", " ", f.get("excerpt") or ""), re.S))
    return value_in_text(f.get("value"), f.get("unit"), f.get("excerpt", ""))


def excerpt_fragments_on_page(excerpt: str, page_text: str) -> int:
    """Models often stitch an excerpt from a column header and a cell ("March 31, 2026 ... 3,626.48").
    Returns the number of fragments if every fragment is verbatim on the page and they occur in
    page order; 0 otherwise. Weaker than a contiguous excerpt, so it caps confidence at medium."""
    frags = [norm_ws(f) for f in re.split(r"\n|\.\.\.|…|\|", excerpt or "")]
    frags = [f for f in frags if len(f) >= 3]
    if len(frags) < 2:
        return 0
    pg, pos = norm_ws(page_text), 0
    for f in frags:
        i = pg.find(f, pos)
        if i < 0:
            return 0
        pos = i + len(f)
    return len(frags)


def validate_fields(fields: dict[str, dict], doc: DocumentIndex | None) -> None:
    for f in fields.values():
        checks: list[dict] = []
        if f.get("agreement") == "disagree":
            f.update(status="conflict", confidence="none", score=0.0,
                     checks=[{"id": "readers_agree", "ok": False, "text": "readers disagree: " +
                              "; ".join(f"{c['reader']}={c['value']} (PDF p.{c['pdf_page']})" for c in f.get("candidates", []))}])
            continue
        if f.get("value") is None:
            f.update(status="missing", confidence="none", score=0.0,
                     checks=[{"id": "found", "ok": False, "text": "; ".join(f.get("notes") or ["not found"])}])
            continue
        page_text = doc.text(f["pdf_page"]) if (doc and f.get("pdf_page")) else ""
        on_page = excerpt_on_page(f.get("excerpt", ""), page_text) if page_text else None
        frags = excerpt_fragments_on_page(f.get("excerpt", ""), page_text) if (page_text and on_page is False) else 0
        v_in = value_evidenced(f)
        if frags:
            checks.append({"id": "excerpt_on_page", "ok": True, "weak": True,
                           "text": f"excerpt found on cited page as {frags} verbatim fragments in page order (not one contiguous quote)"})
        else:
            checks.append({"id": "excerpt_on_page", "ok": on_page,
                           "text": "excerpt found on cited page" if on_page else ("excerpt NOT found on cited page" if on_page is False else "page text not available")})
        checks.append({"id": "value_in_excerpt", "ok": v_in, "text": ("classification rule matches the excerpt" if f.get("evidence_regex") else "value appears in excerpt")
                       if v_in else "value not visible in excerpt"})
        page_src = doc.pages[f["pdf_page"] - 1].source if (doc and f.get("pdf_page") and f["pdf_page"] <= len(doc.pages)) else None
        ocr_ok = page_src in ("text-layer", None)
        checks.append({"id": "text_quality", "ok": ocr_ok, "text": "native text layer" if page_src == "text-layer" else
                       ("OCR text: verify against the page image" if page_src == "ocr" else "no page text")})
        ctx = f.get("checks_extra") or {}
        ctx_ok = True
        for cid, text_ok, text_bad in (("header_ok", "table header confirms the period columns", "table header does not confirm the period columns"),
                                       ("unit_ok", "unit marker found (₹ million)", "unit marker missing or different"),
                                       ("mentions_agree", "all mentions in the document agree", "mentions in the document disagree"),
                                       ("page_shown", "cited page was among the pages given to the model", "cited page was NOT among the pages given to the model")):
            if cid in ctx:
                checks.append({"id": cid, "ok": bool(ctx[cid]), "text": text_ok if ctx[cid] else text_bad})
                ctx_ok = ctx_ok and bool(ctx[cid])
        agr = f.get("agreement")
        agr_text = {"agree": "code reader and LLM reader agree", "single": "only one reader found a value",
                    "human": "hand-labelled verified dataset",
                    "single_reader_mode": "LLM reader only (no second reader)" if f.get("reader") == "llm" else "deterministic reader only (LLM off or unavailable)"}.get(agr, "")
        if agr_text:
            checks.append({"id": "readers", "ok": agr in ("agree", "human", "single_reader_mode"), "text": agr_text})
        score = (0.35 if on_page else 0.15 if frags else 0) + (0.35 if v_in else 0) + (0.10 if ocr_ok else 0) + (0.10 if ctx_ok else 0) + \
                {"agree": 0.10, "human": 0.10, "single_reader_mode": 0.08, "single": 0.03}.get(agr, 0)
        f["score"] = round(score, 2)
        f["confidence"] = "high" if score >= 0.85 else "medium" if score >= 0.6 else "low"
        if frags:
            f["score"] = round(min(score, 0.84), 2)
            f["confidence"] = "medium"
        f["status"] = "verified" if (on_page and v_in and ctx_ok and ocr_ok and agr != "single") else "review"
        f["checks"] = checks


def parse_ts(s) -> tuple[dt.datetime | None, str]:
    """Returns (timestamp, precision). A date without a time is accepted but flagged."""
    if s is None:
        return None, "none"
    if isinstance(s, dt.datetime):
        return (s if s.tzinfo else s.replace(tzinfo=dt.timezone.utc)), "time"
    if isinstance(s, dt.date):
        return dt.datetime(s.year, s.month, s.day, tzinfo=dt.timezone.utc), "date"
    s = str(s).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc), "date"
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)), "time"
    except ValueError:
        return None, "invalid"


def check_snapshots(reg: Registry, snapshots: list[dict], now: dt.datetime, as_of: dt.datetime | None = None) -> list[dict]:
    """Freshness is measured at the appraisal date (`as_of`, from case.yaml `appraisal_as_of`) when one
    is set, so a pinned appraisal does not decay with the calendar; otherwise at the run time. A
    retrieval time later than the run time is a clock or data error ('future')."""
    rules = reg.sources.get("staleness", {})
    ref = as_of or now
    out = []
    for s in snapshots:
        ts, prec = parse_ts(s.get("retrieved_at"))
        rule = rules.get(s.get("kind"), rules.get("default", {"max_age_hours": 168}))
        age_h = (ref - ts).total_seconds() / 3600 if ts else None
        rec = dict(s)
        rec.update(retrieved_precision=prec, age_hours=round(max(age_h, 0.0), 1) if age_h is not None else None,
                   max_age_hours=rule["max_age_hours"], age_measured_at=ref.isoformat(timespec="seconds"))
        if ts is None:
            rec["freshness"] = "unknown"
        elif (now - ts).total_seconds() / 3600 < -1:
            rec["freshness"] = "future"          # retrieval time after the run time: clock or data error
        elif age_h > rule["max_age_hours"]:
            rec["freshness"] = "stale"
        else:
            rec["freshness"] = "fresh"
        out.append(rec)
    return out
