"""M2 · Reader consensus, plus the hand-labelled gold reader used for demos and evaluation.

Two independent readers (code and LLM) are a machine version of the four-eyes principle:
  agree     -> one value, high confidence (evidence is still checked in M3)
  one only  -> that value, flagged "single reader"
  disagree  -> no value; the field is locked and a reviewer chooses. Nothing is picked silently.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..core.config import Registry
from ..core.numbers import jsonable, to_decimal, values_equal


def gold_reader(reg: Registry, doc=None) -> dict[str, dict]:
    path = reg.case_dir / reg.case.get("gold", "gold.json")
    if not path.exists():
        return {}
    out = {}
    for g in json.loads(path.read_text(encoding="utf-8")):
        fdef = reg.fields.get(g["key"], {})
        v = g["value"]
        if g.get("unit") not in ("text", "date") and v is not None:
            v = jsonable(to_decimal(v))
        out[g["key"]] = {"key": g["key"], "label": fdef.get("label", g.get("label", g["key"])), "group": g.get("group", fdef.get("group", "other")),
                         "unit": g.get("unit"), "period": g.get("period", "-") or "-", "critical": bool(g.get("critical")),
                         "value": v, "pdf_page": g.get("pdf_page"), "list": fdef.get("list"),
                         "rhp_page": (doc.printed(g.get("pdf_page")) if doc else (str(g["rhp_page"]) if g.get("rhp_page") else None)),
                         "excerpt": g.get("excerpt", ""), "doc_id": "rhp", "source": "RHP", "tier": 1, "reader": "gold",
                         "method": "Verified dataset (hand-labelled from the RHP)", "notes": [], "mentions": [],
                         "dynamic": g["key"] not in reg.fields}
    return out


def merge(readers: dict[str, dict[str, dict]]) -> dict[str, dict]:
    keys: list[str] = []
    for r in readers.values():
        for k in r:
            if k not in keys:
                keys.append(k)
    out = {}
    order = ["gold", "pattern", "llm"]
    for k in keys:
        recs = [(name, readers[name][k]) for name in order if name in readers and k in readers[name]]
        if len(recs) > 1:
            # a reader whose call failed (degraded LLM run) was not really asked: no "single reader" demotion
            recs = [(n, r) for n, r in recs if not r.get("llm_failed")] or recs
        with_val = [(n, r) for n, r in recs if r.get("value") is not None]
        base = dict(recs[0][1])
        base["readers"] = {n: r.get("value") for n, r in recs}
        if not with_val:
            base["agreement"] = "none"
            base["value"] = None
            base["notes"] = sorted({x for _, r in recs for x in r.get("notes", [])})
            out[k] = base
            continue
        unit = with_val[0][1]["unit"]
        first_name, first = with_val[0]
        if len(with_val) == 1:
            chosen = dict(first)
            # "single" = another reader was asked and found nothing; a field only one reader covers is not a disagreement
            chosen["agreement"] = "human" if first_name == "gold" else ("single" if len(recs) > 1 else "single_reader_mode")
        elif all(values_equal(first["value"], r["value"], unit, first.get("list")) for _, r in with_val[1:]):
            chosen = dict(first)       # code-located evidence is preferred when readers agree
            chosen["agreement"] = "agree"
            chosen["method"] = " + ".join(r["method"] for _, r in with_val)
        else:
            chosen = dict(first)
            chosen["agreement"] = "disagree"
            chosen["candidates"] = [{"reader": n, "value": r["value"], "pdf_page": r.get("pdf_page"),
                                     "rhp_page": r.get("rhp_page"), "excerpt": r.get("excerpt", "")} for n, r in with_val]
            chosen["value"] = None     # locked until a reviewer chooses
        chosen["readers"] = base["readers"]
        out[k] = chosen
    return out
