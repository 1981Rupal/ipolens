"""Evaluation harness: measures what the pilot gates promise, per IPO and per reader.

  python -m ipolens.eval.harness --case tonbo --reader pattern
  python -m ipolens.eval.harness --case tonbo --reader llm --provider ollama      (needs a model)

Writes reports/scorecard_<case>_<reader>.json and .md with:
  field accuracy (all / critical) vs the hand-labelled gold set
  page-citation agreement with gold, and evidence validity (excerpt on page + value in excerpt)
  verification rate, calculation accuracy vs independent hand computation, tie-outs,
  note-section completeness, and machine time to first draft
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from fractions import Fraction
from pathlib import Path

from ..core.config import ROOT, load_registry
from ..core.numbers import values_equal
from ..extract.llm.adapters import adapter_from_env
from ..ingest.pdf import ingest_pdf
from ..pipeline import compute, extract
from ..validate.evidence import excerpt_on_page, value_evidenced

REPORTS = ROOT / "reports"


def independent_metrics(gold: dict, snaps: dict) -> dict[str, Fraction]:
    """Key metrics recomputed with exact fractions outside the engine. `gold` maps key -> {"value"}:
    pass the engine's own inputs to test formula correctness, or the gold set to test end to end."""
    g = lambda k: Fraction(str(gold[k]["value"]))
    s = lambda k: Fraction(str(snaps[k]))
    out = {}
    def put(k, f):
        try:
            out[k] = f()
        except (KeyError, ZeroDivisionError):
            pass
    put("issue_size_cr", lambda: g("offer_shares") * s("price_band_high") / 10**7)
    put("mcap_cr", lambda: g("post_offer_shares") * s("price_band_high") / 10**7)
    put("offer_pct_equity", lambda: g("offer_shares") / g("post_offer_shares") * 100)
    put("pe_FY26", lambda: s("price_band_high") / g("eps_diluted_FY26"))
    put("pb_Q1FY27", lambda: s("price_band_high") / g("nav_Q1FY27"))
    put("rev_growth_FY26", lambda: (g("revenue_FY26") / g("revenue_FY25") - 1) * 100)
    put("pat_growth_FY26", lambda: (g("pat_FY26") / g("pat_FY25") - 1) * 100)
    put("ebitda_margin_FY26", lambda: (g("pbt_FY26") + g("finance_costs_FY26") + g("depreciation_FY26") - g("other_income_FY26")) / g("revenue_FY26") * 100)
    put("pat_margin_FY26", lambda: g("pat_FY26") / g("total_income_FY26") * 100)
    put("de_FY26", lambda: (g("st_borrowings_FY26") + g("lt_borrowings_FY26")) / g("total_equity_FY26"))
    put("roe_FY26", lambda: g("pat_FY26") / ((g("total_equity_FY26") + g("total_equity_FY25")) / 2) * 100)
    put("anchor_pct_issue", lambda: s("anchor_amount_cr") / (g("offer_shares") * s("price_band_high") / 10**7) * 100)
    put("stop_loss_price", lambda: s("price_band_high") * Fraction(95, 100))
    return out


def run(case: str, reader: str, provider: str | None = None) -> dict:
    t_ingest = time.time()
    reg = load_registry(case)
    doc = ingest_pdf(reg.case_dir / "rhp.pdf", doc_id="rhp")
    ingest_s = time.time() - t_ingest
    gold_path = reg.case_dir / reg.case.get("gold", "gold.json")
    gold = {g["key"]: g for g in json.loads(gold_path.read_text(encoding="utf-8"))} if gold_path.exists() else {}
    adapter = adapter_from_env(provider) if reader in ("llm", "pattern+llm") else None
    t0 = time.time()
    ex = extract(reg, doc, reader, adapter=adapter)
    snap = compute(reg, doc, ex, [])
    elapsed = time.time() - t0
    F = snap["fields"]
    rows = []
    for k, g in gold.items():
        f = F.get(k)
        v = f.get("value") if f else None
        rows.append({"key": k, "critical": bool(g.get("critical")), "gold": g["value"], "got": v,
                     "value_ok": f is not None and values_equal(v, g["value"], g["unit"], (reg.fields.get(k) or {}).get("list")),
                     "page_ok": bool(f) and f.get("pdf_page") == g.get("pdf_page"),
                     "evidence_ok": bool(f) and v is not None and bool(excerpt_on_page(f.get("excerpt", ""), doc.text(f.get("pdf_page") or 0)))
                                    and value_evidenced(f),
                     "status": f["status"] if f else "absent"})
    n = len(rows)
    crit = [r for r in rows if r["critical"]]
    snaps = {s["key"]: s["value"] for s in snap["snapshots"]}
    used = {k: {"value": f["value"]} for k, f in F.items() if f.get("value") is not None and f["unit"] not in ("text", "date")}
    ind = independent_metrics(used, snaps)           # formula correctness: same inputs as the engine
    e2e = independent_metrics(gold, snaps)           # end to end: gold inputs
    e2e_ok = sum(1 for k, want in e2e.items() if snap["metrics"].get(k, {}).get("value") is not None
                 and abs(Fraction(str(snap["metrics"][k]["value"])) - want) <= Fraction(1, 10**18))
    calc_rows = []
    for k, want in ind.items():
        m = snap["metrics"].get(k)
        got = Fraction(str(m["value"])) if m and m.get("value") is not None else None
        calc_rows.append({"metric": k, "computed": got is not None, "ok": got is not None and abs(got - want) <= Fraction(1, 10**18),
                          "engine": m and m.get("value"), "status": m and m["status"], "independent": float(want)})
    pct = lambda a, b: round(100 * a / b, 2) if b else None
    s = snap["summary"]
    card = {
        "case": case, "issuer": reg.case.get("issuer"), "reader": reader, "model": ex.get("model"), "at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "config": snap["registry"]["versions"], "document_sha256": doc.record.sha256,
        "extraction": {"gold_fields": n, "value_accuracy_pct": pct(sum(r["value_ok"] for r in rows), n),
                       "critical_fields": len(crit), "critical_accuracy_pct": pct(sum(r["value_ok"] for r in crit), len(crit)),
                       "page_agreement_with_gold_pct": pct(sum(r["page_ok"] for r in rows), n),
                       "evidence_valid_pct": pct(sum(r["evidence_ok"] for r in rows), n),
                       "verified_pct": pct(sum(1 for r in rows if r["status"] in ("verified",)), n),
                       "wrong_values": [r for r in rows if not r["value_ok"] and r["got"] is not None],
                       "missing_values": [r["key"] for r in rows if r["got"] is None]},
        "calculation": {"checked": len(calc_rows), "computed": sum(r["computed"] for r in calc_rows),
                        "accuracy_pct": pct(sum(r["ok"] for r in calc_rows), sum(r["computed"] for r in calc_rows)),
                        "coverage_pct": pct(sum(r["computed"] for r in calc_rows), len(calc_rows)),
                        "failures": [r for r in calc_rows if r["computed"] and not r["ok"]],
                        "not_computed": [r["metric"] + " (" + str(r["status"]) + ")" for r in calc_rows if not r["computed"]],
                        "end_to_end_vs_gold_pct": pct(e2e_ok, len(e2e)), "metrics_computed": s["metrics_computed"], "metrics_total": s["metrics_total"]},
        "tie_outs": s["tie_outs"], "note_sections_populated_pct": s["sections_populated_pct"],
        "policy": s["policy"], "open_exceptions": s["exceptions_open"],
        "time_to_first_draft_s": round(elapsed, 2), "time_end_to_end_s": round(elapsed + ingest_s, 2), "ingest_s": round(ingest_s, 2),
        "timings_ms": snap["timings"], "llm_status": snap.get("llm_status"),
        "llm_calls": ex.get("llm_calls", []),
        "gates": {}}
    e, c = card["extraction"], card["calculation"]
    card["gates"] = {"pilot_gate_fields_95": e["critical_accuracy_pct"] is not None and e["critical_accuracy_pct"] >= 95,
                     "pilot_gate_calc_100": c["accuracy_pct"] == 100.0,
                     "traceability_100": e["evidence_valid_pct"] == 100.0 if e["evidence_valid_pct"] is not None else None,
                     "sections_90": s["sections_populated_pct"] >= 90}
    REPORTS.mkdir(exist_ok=True)
    stem = f"scorecard_{case}_{reader.replace('+', '_')}"
    (REPORTS / f"{stem}.json").write_text(json.dumps(card, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (REPORTS / f"{stem}.md").write_text(to_md(card), encoding="utf-8")
    return card


def to_md(c: dict) -> str:
    e, k = c["extraction"], c["calculation"]
    yes = lambda b: "✅" if b else ("—" if b is None else "❌")
    lines = [f"# Scorecard · {c['issuer']} · reader `{c['reader']}`" + (f" · `{c['model']}`" if c.get("model") else ""), "",
             f"Measured {c['at']} on document sha256 `{c['document_sha256'][:16]}…`. Config {json.dumps(c['config'])}.", "",
             "| Measure | Result | Gate |", "|---|---|---|",
             f"| Field accuracy, critical fields (vs hand-labelled gold) | **{e['critical_accuracy_pct']}%** of {e['critical_fields']} | ≥95% {yes(c['gates']['pilot_gate_fields_95'])} |",
             f"| Field accuracy, all gold fields | {e['value_accuracy_pct']}% of {e['gold_fields']} | |",
             f"| Evidence valid, strict (one contiguous excerpt on the cited page, value inside) | {e['evidence_valid_pct']}% | 100% {yes(c['gates']['traceability_100'])} |",
             f"| Cited page agrees with gold | {e['page_agreement_with_gold_pct']}% | |",
             f"| Fields verified without human help | {e['verified_pct']}% | |",
             f"| Calculation accuracy vs independent exact arithmetic (of metrics computed) | **{k['accuracy_pct']}%** of {k['computed']} | 100% {yes(c['gates']['pilot_gate_calc_100'])} |",
             f"| Calculation coverage (key metrics computable from extracted inputs) | {k['coverage_pct']}% of {k['checked']} | |",
             f"| Key metrics equal to values computed from gold inputs (end to end) | {k['end_to_end_vs_gold_pct']}% | |",
             f"| Metrics computed | {k['metrics_computed']}/{k['metrics_total']} | |",
             f"| Tie-outs | {c['tie_outs']} | |",
             f"| IC note sections populated | {c['note_sections_populated_pct']}% | ≥90% {yes(c['gates']['sections_90'])} |",
             f"| Machine time to first draft (extraction + compute, document already ingested) | {c['time_to_first_draft_s']} s"
             + (f" (+ {round(sum(x.get('ms', 0) for x in c['llm_calls']) / 1000, 1)} s model time in {len(c['llm_calls'])} LLM calls as first measured; this run served {sum(1 for x in c['llm_calls'] if x.get('cached'))} from the prompt cache)" if c.get("llm_calls") else "") + " | |",
             f"| End to end including PDF ingestion ({c.get('ingest_s')} s) | {c.get('time_end_to_end_s')} s | |",
             f"| Open exceptions for the reviewer | {c['open_exceptions']} | |"]
    if c.get("llm_status") and c["llm_status"].get("state") != "off":
        lines += [f"| LLM status | {c['llm_status']['state']}{': ' + c['llm_status']['detail'] if c['llm_status'].get('detail') else ''} | |"]
    lines += [""]
    if e["wrong_values"]:
        lines += ["## Wrong values", "", "| Field | Got | Gold |", "|---|---|---|"] + [f"| {r['key']} | {r['got']} | {r['gold']} |" for r in e["wrong_values"]] + [""]
    if k.get("not_computed"):
        lines += ["## Metrics not computed (blocked by a missing or locked input, never guessed)", "", ", ".join(k["not_computed"]), ""]
    if e["missing_values"]:
        lines += ["## Not found (flagged to the reviewer, never filled in)", "", ", ".join(e["missing_values"]), ""]
    lines += ["Note: the gold set covers one IPO (Tonbo Imaging). The deterministic reader's patterns were written against this RHP, "
              "so its Tonbo score shows correctness, not generalisation. Generalisation is measured by adding a second labelled RHP.", ""]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="tonbo")
    ap.add_argument("--reader", default="pattern", choices=["pattern", "llm", "pattern+llm"])
    ap.add_argument("--provider", default=None)
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")       # Windows consoles and pipes default to cp1252
    card = run(a.case, a.reader, a.provider)
    print(to_md(card))


if __name__ == "__main__":
    main()
