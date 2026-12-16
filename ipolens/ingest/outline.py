"""Deterministic outline reader: section headings and opening paragraphs, found by typography.

RHPs set risk-factor titles in numbered bold text and business strengths in bold italics. Reading
them from font flags (no AI) gives the IC note's Strengths and Risks sections verbatim, page-cited
headings, which a reviewer can check in one click.
"""
from __future__ import annotations

import re

import pymupdf

from .pdf import DocumentIndex

BOLD, ITALIC = 16, 2


def _lines(page: pymupdf.Page):
    for b in page.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            spans = [s for s in ln["spans"] if s["text"].strip()]
            if not spans:
                continue
            text = "".join(s["text"] for s in ln["spans"]).strip()
            bold = all((s["flags"] & BOLD) or "Bold" in s["font"] for s in spans)
            italic = all((s["flags"] & ITALIC) or "Ital" in s["font"] for s in spans)
            yield {"text": text, "bold": bold, "italic": italic, "size": spans[0]["size"], "bbox": ln["bbox"]}


def _find_start(doc: pymupdf.Document, start: str, min_page: int) -> int | None:
    for i in range(min_page - 1, doc.page_count):
        for ln in _lines(doc[i]):
            if ln["bold"] and ln["text"].strip().upper() == start.upper():
                return i
    return None


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def read_outline(index: DocumentIndex, spec: dict, min_page: int = 10, max_pages: int = 40) -> dict:
    style = spec["style"]
    doc = index.open()
    try:
        s = _find_start(doc, spec["start"], min_page)
        if s is None:
            return {"status": "not_found", "items": [], "detail": f"heading '{spec['start']}' not found"}
        items: list[dict] = []
        cur: dict | None = None
        started = False
        end = spec.get("end")
        skip_if = [x.lower() for x in spec.get("skip_if", ["industry report", "red herring prospectus", "commissioned", "forward-looking",
                                                         "unless otherwise indicated", "f&s report", "this section", "risk factors"])]
        ok = lambda j: len(j) > 200 and not any(k in j.lower() for k in skip_if)
        para: list[str] = []
        para_page = None
        for i in range(s, min(doc.page_count, s + max_pages)):
            for ln in _lines(doc[i]):
                t = ln["text"]
                if not started:
                    target = spec.get("after", spec["start"]) if style == "first_paragraph_after" else spec["start"]
                    if ln["bold"] and t.strip().upper() == target.upper():
                        started = True
                    continue
                if end and ln["bold"] and t.strip().upper() == end.upper():
                    raise StopIteration
                if style == "bold_italic":
                    if ln["bold"] and ln["italic"] and ln["size"] >= 9.5:
                        if cur and cur["pdf_page"] == i + 1 and not cur["text"].endswith("."):
                            cur["text"] = _clean(cur["text"] + " " + t)
                        else:
                            cur = {"text": _clean(t), "pdf_page": i + 1}
                            items.append(cur)
                    else:
                        cur = None
                elif style == "numbered_bold":
                    if ln["bold"] and re.fullmatch(r"\d{1,3}\.", t.strip()):
                        cur = {"text": "", "pdf_page": i + 1, "n": int(t.strip()[:-1])}
                        items.append(cur)
                    elif cur is not None and ln["bold"] and len(cur["text"]) < 600 and not _looks_like_table(t):
                        if cur["text"].endswith(".") and len(cur["text"]) > 40:
                            cur = None
                        else:
                            cur["text"] = _clean(cur["text"] + " " + t)
                    elif cur is not None and not ln["bold"]:
                        cur = None
                elif style == "first_paragraph_after":
                    if ln["bold"]:
                        if para and ok(_clean(" ".join(para))):
                            raise StopIteration
                        para, para_page = [], None
                        continue
                    para.append(t)
                    para_page = para_page or i + 1
                    joined = _clean(" ".join(para))
                    if len(joined) > 450 and joined.endswith("."):
                        if not ok(joined):
                            para, para_page = [], None
                            continue
                        raise StopIteration
                if len(items) >= spec.get("max_items", 12) and style != "first_paragraph_after":
                    raise StopIteration
    except StopIteration:
        pass
    finally:
        doc.close()
    if style == "first_paragraph_after":
        text = _clean(" ".join(para))
        if not text:
            return {"status": "not_found", "items": []}
        text = _trim(text, 700)
        return {"status": "ok", "items": [{"text": text, "pdf_page": para_page, "rhp_page": index.printed(para_page)}]}
    items = [it for it in items if len(it["text"]) > 15][: spec.get("max_items", 12)]
    for it in items:
        it["rhp_page"] = index.printed(it["pdf_page"])
    return {"status": "ok" if items else "not_found", "items": items}


def _looks_like_table(t: str) -> bool:
    return bool(re.fullmatch(r"[\d,.()%\s-]+", t)) or t.strip() in {"Particulars", "Amount", "Total"}


def _trim(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[:n]
    k = cut.rfind(". ")
    return cut[: k + 1] if k > 200 else cut + "…"
