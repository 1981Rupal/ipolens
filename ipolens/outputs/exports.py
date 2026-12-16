"""M6 · Output generation from one version snapshot.

  working.xlsx    IPO Working: inputs with sources, live formulas over Excel *defined names*
                  (=offer_shares*price_band_high/CRORE reads exactly like the registry), an engine
                  value beside each formula with a parity check, tie-outs, policy, limits,
                  exceptions, lineage and the audit log
  icnote.docx     IC note draft, every line labelled Fact / Calc / System / AI / Human with its source
  icnote.pdf      the same note model rendered to PDF
  exceptions.csv  exception report
  audit.json/csv  hash-chained audit events
  lineage.json    metric -> inputs -> fields -> pages
"""
from __future__ import annotations

import csv
import hashlib
import html
import io
import json

import pymupdf
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.workbook.defined_name import DefinedName

from ..calc.expr import Formula, FormulaError
from ..core.numbers import to_decimal
from ..narrative.note import cite

PURPLE, TERRA, PEACH = "6D276D", "C84318", "FCEFEA"
DISCLAIMER = "Concept for AU SFB · not an official AU product · decision support only: IPOLens never makes or executes an investment decision."
TAG = {"fact": ("Fact", "E9E3EE"), "calc": ("Calc", "D9F2EC"), "system": ("System", "EEEEEE"), "ai": ("AI", "FBE8C0"), "human": ("Human", "F3D9E8")}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _num(v):
    d = to_decimal(v)
    return float(d) if d is not None else None


def _fname(snap, stem, ext):
    issuer = (snap.get("issuer") or snap["case_id"]).split()[0]
    return f"{stem}_{issuer}_v{snap['version']}.{ext}"


# ====================================================================== Excel
def working_xlsx(snap: dict, reg) -> bytes:
    wb = Workbook()
    hdr_font = Font(bold=True, color="FFFFFF")
    hdr_fill = PatternFill("solid", fgColor=PURPLE)
    names: dict[str, str] = {}

    def sheet(title, headers, widths=None):
        ws = wb.create_sheet(title)
        ws.append(headers)
        for c in ws[1]:
            c.font, c.fill = hdr_font, hdr_fill
        ws.freeze_panes = "A2"
        for i, w in enumerate(widths or [], start=1):
            ws.column_dimensions[get_column_letter(i)].width = w
        return ws

    def define(name, ws, row, col=3):
        ref = f"'{ws.title}'!${get_column_letter(col)}${row}"
        try:
            wb.defined_names[name] = DefinedName(name, attr_text=ref)
            names[name] = name
        except Exception:
            names[name] = ref

    cover = wb.active
    cover.title = "Cover"
    s = snap["summary"]
    rows = [("IPO Working", snap.get("issuer")), ("Version", f"v{snap['version']} · computed {snap['computed_at']}"),
            ("Snapshot SHA-256", snap["snapshot_sha256"]), ("Document", f"{snap['document']['file_name']} · sha256 {snap['document']['sha256']}"),
            ("Extraction", f"{snap['mode']}" + (f" · {snap['model']}" if snap.get("model") else "")),
            ("Configuration", json.dumps(snap["registry"]["versions"])), ("Config SHA-256", snap["registry"]["config_sha256"]),
            ("Fields verified", f"{s['fields_verified']}/{s['fields_total']} (critical {s['critical_verified']}/{s['critical_total']})"),
            ("Metrics computed", f"{s['metrics_computed']}/{s['metrics_total']}"), ("Open exceptions", f"{s['exceptions_open']} ({s['exceptions_open_high']} high)"),
            ("Conclusion", snap["gate"]["text"]), ("Approval", (f"Approved by {snap['approval']['actor']} at {snap['approval']['at']}" if snap.get("approval") and snap["approval"].get("valid") else "Not approved (draft)")),
            ("How to read", "Blue = value from a source (see Inputs). Black = live formula. Column 'Engine value' is the IPOLens calculation; 'Parity' must read TRUE."),
            ("Disclaimer", DISCLAIMER)]
    for r in rows:
        cover.append(list(r))
    cover.column_dimensions["A"].width, cover.column_dimensions["B"].width = 22, 120
    for c in cover["A"]:
        c.font = Font(bold=True, color=PURPLE)
    cover["B1"].font = Font(bold=True, size=14)

    # ---- inputs (fields)
    ws = sheet("Inputs", ["Key", "Field", "Value", "Unit", "Period", "Source", "RHP page", "PDF page", "Status", "Confidence", "Readers", "Excerpt", "Reviewer"],
               [26, 40, 18, 9, 9, 8, 9, 9, 11, 11, 20, 70, 40])
    for k, f in snap["fields"].items():
        v = f.get("value")
        cell_v = _num(v) if f["unit"] not in ("text", "date") and v is not None else v
        ov = f.get("override") or {}
        ws.append([k, f["label"], cell_v, f["unit"], f.get("period"), f.get("source", "RHP"), f.get("rhp_page"), f.get("pdf_page"), f["status"],
                   f.get("confidence"), json.dumps(f.get("readers", {}), ensure_ascii=False, default=str), (f.get("excerpt") or "")[:300],
                   f"{ov.get('by')}: {ov.get('reason')}" if ov else ""])
        ws.cell(ws.max_row, 3).font = Font(color="1F4E9E")
        if f["unit"] not in ("text", "date"):
            define(k, ws, ws.max_row)
    # ---- market data
    ws = sheet("Market data", ["Key", "Input", "Value", "Unit", "Source", "Tier", "Retrieved at", "Freshness", "URL"], [24, 28, 14, 8, 50, 6, 26, 10, 60])
    for sn in snap["snapshots"]:
        ws.append([sn["key"], sn["label"], _num(sn["value"]) if sn.get("unit") not in ("text", "date") else sn["value"], sn.get("unit"), sn.get("source"),
                   sn.get("tier"), str(sn.get("retrieved_at")) + (" (time not recorded)" if sn.get("retrieved_precision") == "date" else ""), sn["freshness"], sn.get("url")])
        ws.cell(ws.max_row, 3).font = Font(color="1F4E9E")
        if sn["key"] not in snap["fields"]:
            define(sn["key"], ws, ws.max_row)
    # ---- bank inputs, constants, policy parameters
    ws = sheet("Parameters", ["Name", "Description", "Value", "Source"], [30, 50, 16, 50])
    for k, v in snap["inputs"].items():
        ws.append([k, "Bank input (CME summary / proposal)", _num(v.get("value")) if v.get("value") not in (None, "■■■") else (v.get("value") or "not supplied"), v.get("source", v.get("actor", ""))])
        if v.get("value") not in (None, "■■■"):
            define(k, ws, ws.max_row)
    for k, v in reg.constants.items():
        ws.append([k, "Constant", _num(v), "metrics.yaml"])
        define(k, ws, ws.max_row)
    for k, v in reg.policy.get("parameters", {}).items():
        if _num(v) is not None:
            ws.append(["pol_" + k, f"Policy parameter ({snap['policy']['version']})", _num(v), "policy YAML"])
            define("pol_" + k, ws, ws.max_row)

    # ---- calculations (metrics are defined in dependency order by the engine)
    ws = sheet("Calculations", ["Metric", "Label", "Value (live formula)", "Engine value", "Parity", "Unit", "Period", "Status", "Formula", "Detail"],
               [24, 46, 20, 18, 8, 8, 14, 14, 60, 60])
    order = list(snap["metrics"].keys())
    for mid in order:
        m = snap["metrics"][mid]
        ws.append([mid, m["label"], None, _num(m.get("value")), None, m.get("unit"), m.get("period"), m["status"], m.get("formula"), m.get("detail", "")])
        r = ws.max_row
        define(mid, ws, r)
    for mid in order:
        m = snap["metrics"][mid]
        r = next(i for i in range(2, ws.max_row + 1) if ws.cell(i, 1).value == mid)
        usable = m["status"] in ("ok", "provisional", "flagged")
        if usable:
            try:
                f = Formula(m.get("formula_expanded") or m["formula"])
                ws.cell(r, 3).value = f.to_excel(lambda n: names.get(n, n))
                ws.cell(r, 5).value = f"=ABS(C{r}-D{r})<=MAX(1E-9,ABS(D{r})*1E-12)"
            except FormulaError:
                ws.cell(r, 3).value = _num(m.get("value"))
        elif m["status"] == "reviewer_override":
            ws.cell(r, 3).value = _num(m.get("value"))
            ws.cell(r, 3).font = Font(color=TERRA, bold=True)
        else:
            ws.cell(r, 3).value = m["status"].replace("_", " ")
            ws.cell(r, 3).font = Font(color=TERRA)

    # ---- financial table (formulas point to the named inputs)
    periods = sorted(reg.periods.periods, key=lambda p: p.column)
    ws = sheet("Financials", ["₹ mn (restated consolidated)"] + [p.id for p in periods], [36] + [14] * len(periods))
    for label, stem in (("Revenue from operations", "revenue"), ("Other income", "other_income"), ("Total income", "total_income"), ("EBITDA (calc)", "ebitda"),
                        ("Finance costs", "finance_costs"), ("Depreciation", "depreciation"), ("Profit before tax", "pbt"), ("Profit after tax", "pat"),
                        ("Diluted EPS (₹)", "eps_diluted"), ("Total equity", "total_equity"), ("Borrowings (ST)", "st_borrowings"), ("Borrowings (LT)", "lt_borrowings"),
                        ("Net cash from operations", "ocf"), ("EBITDA margin %", "ebitda_margin"), ("PAT margin %", "pat_margin"), ("Debt / equity", "de"),
                        ("Revenue growth %", "rev_growth"), ("PAT growth %", "pat_growth"), ("Return on avg equity %", "roe")):
        ws.append([label] + [f"={stem}_{p.id}" if f"{stem}_{p.id}" in names else "—" for p in periods])

    if snap.get("peers"):
        ws = sheet("Peers", ["Company", "Basis", "Revenue ₹ mn", "Face value", "Close price", "P/E", "EPS basic", "EPS diluted", "RoNW %", "NAV", "RHP page"], [44, 13, 14, 10, 12, 9, 10, 11, 9, 10, 9])
        for p in snap["peers"]:
            ws.append([p["name"], p["basis"]] + [_num(p.get(c)) for c in ("revenue_mn", "face_value", "close_price", "pe", "eps_basic", "eps_diluted", "ronw", "nav")] + [p.get("rhp_page")])

    ws = sheet("Tie-outs", ["Check", "Left (live)", "Right (live)", "Status", "Detail"], [60, 18, 18, 12, 70])
    for t in snap["tie_outs"]:
        row = [t["label"], None, None, t["status"], t.get("detail", "")]
        ws.append(row)
        r = ws.max_row
        if t["status"] in ("pass", "fail"):
            for col, key in ((2, "lhs_formula"), (3, "rhs_formula")):
                try:
                    exp = t[key]
                    if "{prefix:" in exp:
                        dyn = sorted(k for k, f in snap["fields"].items() if f.get("dynamic") and k.startswith("peer_pe_"))
                        exp = exp.replace("{prefix:peer_pe_}", ", ".join(dyn))
                    ws.cell(r, col).value = Formula(exp).to_excel(lambda n: names.get(n, n))
                except FormulaError:
                    pass

    pol = snap["policy"]
    ws = sheet("Policy", ["Rule", "Label", "Bank clause", "Reference", "Threshold", "Actual", "Status", "Detail", "Reviewer note"], [14, 44, 14, 26, 28, 50, 14, 70, 50])
    for r in pol["rules"]:
        ws.append([r["id"], r["label"], r.get("bank_clause") or "unmapped", r.get("clause"), r.get("threshold"), r.get("actual"), r["status"], r.get("detail"), r.get("reviewer_note")])
    ws.append([])
    ws.append(["Limit", "Label", "Limit ₹ Cr", "Used ₹ Cr", "Proposed ₹ Cr", "After ₹ Cr", "Headroom ₹ Cr", "Utilisation %", "Status"])
    for l in pol["limits"]:
        ws.append([l["id"], l["label"], _num(l["limit"]), _num(l["used"]), _num(l["proposed"]), _num(l["after"]), _num(l["headroom"]),
                   round(l["utilisation_pct"], 2) if isinstance(l.get("utilisation_pct"), float) else None, l["status"]])

    ws = sheet("Exceptions", ["ID", "Type", "Severity", "State", "Title", "Detail", "Decision", "Value", "Reason", "By", "At"], [26, 18, 9, 9, 50, 80, 14, 20, 50, 12, 22])
    for x in snap["exceptions"]:
        r = x.get("resolution") or {}
        ws.append([x["id"], x["type"], x["severity"], x["state"], x["title"], x["detail"], r.get("action"), json.dumps(r.get("value"), ensure_ascii=False, default=str) if r.get("value") is not None else "",
                   r.get("reason"), r.get("actor"), r.get("at")])

    ws = sheet("Lineage", ["Metric", "Input", "Kind", "Value", "Source"], [24, 26, 10, 18, 60])
    for mid, m in snap["metrics"].items():
        for i in m.get("inputs", []):
            ref = i.get("ref") or {}
            src = (f"RHP p.{ref.get('rhp_page')} (PDF p.{ref.get('pdf_page')})" if ref.get("pdf_page") else ref.get("source") or "")
            ws.append([mid, i["name"], i.get("kind"), i.get("value") if not isinstance(i.get("value"), (dict, list)) else str(i.get("value")), src])

    for ws in wb.worksheets[1:]:
        for row in ws.iter_rows(min_row=2):
            for c in row:
                c.alignment = Alignment(vertical="top", wrap_text=isinstance(c.value, str) and len(c.value) > 40)
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


# ====================================================================== Word
def _shade(run, hex_fill):
    rpr = run._element.get_or_add_rPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    rpr.append(shd)


def _tag_text(line) -> str:
    kind = line["kind"]
    label = TAG[kind][0]
    refs = [cite(r) for r in line.get("refs", []) if r and r.get("type") in ("field", "snapshot")]
    refs = [r for r in refs if r]
    if kind == "ai" and line.get("model"):
        refs = [line["model"]]
    return f" [{label}{' · ' + '; '.join(dict.fromkeys(refs)) if refs else ''}]"


def icnote_docx(snap: dict, reg) -> bytes:
    d = Document()
    st = d.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10.5)
    sec = d.sections[0]
    approved = bool(snap.get("approval") and snap["approval"].get("valid"))
    sec.header.paragraphs[0].text = f"IPOLens · IC note {'APPROVED' if approved else 'DRAFT'} v{snap['version']} · {DISCLAIMER}"
    sec.header.paragraphs[0].runs[0].font.size = Pt(7.5)
    sec.footer.paragraphs[0].text = f"Snapshot {snap['snapshot_sha256'][:16]} · note fingerprint {snap['note_fingerprint']} · document sha256 {snap['document']['sha256'][:16]}"
    sec.footer.paragraphs[0].runs[0].font.size = Pt(7.5)
    h = d.add_heading(f"Investment Committee Note — IPO appraisal", 0)
    h.runs[0].font.color.rgb = RGBColor.from_string(PURPLE)
    p = d.add_paragraph()
    p.add_run(f"{snap.get('issuer')} · {snap['board'].upper()} · version v{snap['version']} ({snap['computed_at']}) · policy {snap['policy']['version']}").bold = True
    p = d.add_paragraph("Labels: ")
    for k in ("fact", "calc", "system", "ai", "human"):
        r = p.add_run(f" {TAG[k][0]} ")
        _shade(r, TAG[k][1])
        p.add_run(" ")
    p.add_run(" Fact = extracted with source; Calc = system calculation; System = template text from verified values; AI = AI-written, number-guarded; Human = written by a person.").italic = True
    for s in snap["note"]["sections"]:
        hh = d.add_heading(s["title"], 1)
        hh.runs[0].font.color.rgb = RGBColor.from_string(PURPLE)
        ap = s.get("approval", {})
        meta = d.add_paragraph()
        mr = meta.add_run(f"Reviewer status: {ap.get('state', 'pending').replace('_', ' ')}" + (f" · {ap.get('by')} {ap.get('at')}" if ap.get("by") else ""))
        mr.font.size, mr.italic = Pt(8), True
        for line in s.get("lines", []):
            para = d.add_paragraph(style="List Bullet" if s["id"] in ("strengths", "risks") else None)
            if line.get("label"):
                para.add_run(line["label"] + ": ").bold = True
            para.add_run(line["text"])
            t = para.add_run(_tag_text(line))
            t.font.size = Pt(7.5)
            _shade(t, TAG[line["kind"]][1])
        for tb in s.get("tables", []):
            cap = d.add_paragraph()
            cr = cap.add_run(tb["title"] + f"  [{TAG[tb['kind']][0]}]")
            cr.bold, cr.font.size = True, Pt(9)
            table = d.add_table(rows=1, cols=len(tb["columns"]))
            table.style = "Light Grid Accent 4"
            for i, c in enumerate(tb["columns"]):
                table.rows[0].cells[i].text = str(c)
            for row in tb["rows"]:
                cells = table.add_row().cells
                for i, c in enumerate(row):
                    cells[i].text = "" if c is None else str(c)
            for row in table.rows:
                for c in row.cells:
                    for pp in c.paragraphs:
                        for rr in pp.runs:
                            rr.font.size = Pt(8)
    d.add_paragraph()
    fin = d.add_paragraph(DISCLAIMER)
    fin.alignment = WD_ALIGN_PARAGRAPH.CENTER
    fin.runs[0].font.size = Pt(8)
    bio = io.BytesIO()
    d.save(bio)
    return bio.getvalue()


# ====================================================================== PDF (same model)
def icnote_html(snap: dict) -> str:
    e = html.escape
    out = [f"<h1>Investment Committee Note — IPO appraisal</h1><p class='meta'>{e(snap.get('issuer') or '')} · {snap['board'].upper()} · v{snap['version']} · {e(snap['computed_at'])} · policy {e(snap['policy']['version'])}"
           f" · {'APPROVED' if snap.get('approval') and snap['approval'].get('valid') else 'DRAFT'}</p><p class='meta'>{e(DISCLAIMER)}</p>"]
    for s in snap["note"]["sections"]:
        out.append(f"<h2>{e(s['title'])}</h2><p class='meta'>Reviewer status: {e(s.get('approval', {}).get('state', 'pending').replace('_', ' '))}</p>")
        for line in s.get("lines", []):
            lab = f"<b>{e(line['label'])}:</b> " if line.get("label") else ""
            out.append(f"<p>{lab}{e(line['text'])} <span class='tg {line['kind']}'>{e(_tag_text(line).strip())}</span></p>")
        for tb in s.get("tables", []):
            out.append(f"<p class='cap'>{e(tb['title'])}</p><table><tr>" + "".join(f"<th>{e(str(c))}</th>" for c in tb["columns"]) + "</tr>")
            for row in tb["rows"]:
                out.append("<tr>" + "".join(f"<td>{e('' if c is None else str(c))}</td>" for c in row) + "</tr>")
            out.append("</table>")
    out.append(f"<p class='meta'>Snapshot {snap['snapshot_sha256']} · note fingerprint {snap['note_fingerprint']}</p>")
    return "".join(out)


CSS = """body{font-family:sans-serif;font-size:9pt;color:#111} h1{font-size:15pt;color:#6D276D} h2{font-size:11.5pt;color:#6D276D;margin-top:10pt}
.meta{font-size:7.5pt;color:#666} .cap{font-weight:bold;font-size:8.5pt} table{border-collapse:collapse;width:100%} th{background:#6D276D;color:#fff;font-size:7pt;text-align:left;padding:2px}
td{border:1px solid #ccc;font-size:7pt;padding:2px} .tg{font-size:6.5pt;color:#444;background:#eee} .tg.calc{background:#D9F2EC} .tg.ai{background:#FBE8C0} .tg.fact{background:#E9E3EE} .tg.human{background:#F3D9E8}"""


def icnote_pdf(snap: dict, reg) -> bytes:
    story = pymupdf.Story(html=icnote_html(snap), user_css=CSS)
    bio = io.BytesIO()
    writer = pymupdf.DocumentWriter(bio)
    mediabox = pymupdf.paper_rect("a4")
    where = mediabox + (40, 50, -40, -50)
    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()
    return bio.getvalue()


# ====================================================================== CSV / JSON
def exceptions_csv(snap: dict) -> bytes:
    bio = io.StringIO()
    w = csv.writer(bio)
    w.writerow(["id", "type", "severity", "state", "title", "detail", "decision", "value", "reason", "by", "at", "version"])
    for x in snap["exceptions"]:
        r = x.get("resolution") or {}
        w.writerow([x["id"], x["type"], x["severity"], x["state"], x["title"], x["detail"], r.get("action", ""),
                    json.dumps(r.get("value"), ensure_ascii=False, default=str) if r.get("value") is not None else "", r.get("reason", ""), r.get("actor", ""), r.get("at", ""), snap["version"]])
    return ("﻿" + bio.getvalue()).encode("utf-8")


def lineage(snap: dict) -> dict:
    out = {}
    for mid, m in snap["metrics"].items():
        out[mid] = {"label": m["label"], "value": m.get("value"), "unit": m.get("unit"), "status": m["status"], "formula": m.get("formula"),
                    "inputs": [{"name": i["name"], "kind": i.get("kind"), "value": i.get("value"), "pdf_page": (i.get("ref") or {}).get("pdf_page"),
                                "rhp_page": (i.get("ref") or {}).get("rhp_page"), "source": (i.get("ref") or {}).get("source")} for i in m.get("inputs", [])]}
    return {"case_id": snap["case_id"], "version": snap["version"], "snapshot_sha256": snap["snapshot_sha256"], "metrics": out}


def render(kind: str, snap: dict, reg, events=None, viewer=None) -> tuple[bytes, str, str]:
    if kind == "working.xlsx":
        return working_xlsx(snap, reg), _fname(snap, "IPO_Working", "xlsx"), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if kind == "icnote.docx":
        return icnote_docx(snap, reg), _fname(snap, "IC_Note", "docx"), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    if kind == "icnote.pdf":
        return icnote_pdf(snap, reg), _fname(snap, "IC_Note", "pdf"), "application/pdf"
    if kind == "exceptions.csv":
        return exceptions_csv(snap), _fname(snap, "Exception_Report", "csv"), "text/csv"
    if kind == "lineage.json":
        return json.dumps(lineage(snap), ensure_ascii=False, indent=1, default=str).encode(), _fname(snap, "Lineage", "json"), "application/json"
    if kind == "snapshot.json":
        return json.dumps(snap, ensure_ascii=False, indent=1, default=str).encode(), _fname(snap, "Snapshot", "json"), "application/json"
    if kind == "audit.json":
        return json.dumps({"case_id": snap["case_id"], "events": events or []}, ensure_ascii=False, indent=1, default=str).encode(), _fname(snap, "Audit_Trail", "json"), "application/json"
    if kind == "audit.csv":
        bio = io.StringIO()
        w = csv.writer(bio)
        cols = ["seq", "ts", "actor", "role", "action", "target", "before", "after", "reason", "version", "prev_hash", "hash"]
        w.writerow(cols)
        for ev in events or []:
            w.writerow([ev.get(c) for c in cols])
        return ("﻿" + bio.getvalue()).encode("utf-8"), _fname(snap, "Audit_Trail", "csv"), "text/csv"
    raise ValueError(f"unknown export '{kind}'")
