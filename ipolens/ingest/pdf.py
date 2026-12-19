"""M1 · Document ingestion.

Registers a document (checksum, type, version, owner, confidentiality, timestamp), reads text per
page with PyMuPDF, maps PDF page numbers to printed RHP page numbers, and sends pages with no text
layer to OCR (Tesseract via PyMuPDF) when an OCR engine is installed. Pages that need OCR but cannot
get it are reported, never silently skipped.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import time
from collections import Counter
from dataclasses import dataclass, field, asdict
from pathlib import Path

import pymupdf

from ..core.config import ROOT

CACHE_DIR = Path(os.environ.get("IPOLENS_CACHE_DIR", ROOT / "var" / "cache"))
MAX_PDF_BYTES = int(os.environ.get("IPOLENS_MAX_PDF_MB", "60")) * 1024 * 1024
MAX_PAGES = int(os.environ.get("IPOLENS_MAX_PAGES", "2000"))
LOW_TEXT_CHARS = 40
# OCR is the expensive path (Tesseract at full-page resolution). Bound it so one scanned upload cannot
# occupy a worker for hours: at most OCR_MAX_PAGES pages, at most OCR_BUDGET_S seconds, dpi clamped.
# Pages beyond the cap are reported as needing OCR (an exception the reviewer sees), never skipped silently.
OCR_MAX_PAGES = max(0, int(os.environ.get("IPOLENS_OCR_MAX_PAGES", "60")))
OCR_DPI = min(300, max(100, int(os.environ.get("IPOLENS_OCR_DPI", "300"))))
OCR_BUDGET_S = float(os.environ.get("IPOLENS_OCR_BUDGET_S", "300"))


class IngestError(Exception):
    pass


@dataclass
class PageText:
    pdf: int
    printed: str | None
    text: str
    source: str = "text-layer"        # text-layer | ocr | none
    ocr_confidence: float | None = None


@dataclass
class DocumentRecord:
    doc_id: str
    file_name: str
    doc_type: str
    tier: int
    version_date: str | None
    source_owner: str | None
    confidentiality: str
    sha256: str
    size_bytes: int
    page_count: int
    page_offset: int
    ingested_at: str
    ocr_engine: str | None
    ocr_pages: list[int] = field(default_factory=list)
    needs_ocr_unavailable: list[int] = field(default_factory=list)
    label_mismatch_pages: list[int] = field(default_factory=list)
    ocr_capped_pages: list[int] = field(default_factory=list)


def ocr_available() -> str | None:
    if shutil.which("tesseract") or os.environ.get("TESSDATA_PREFIX"):
        return "tesseract"
    return None


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def validate_pdf_bytes(b: bytes) -> None:
    if len(b) > MAX_PDF_BYTES:
        raise IngestError(f"file is larger than {MAX_PDF_BYTES // 1048576} MB")
    if not b[:1024].lstrip().startswith(b"%PDF-"):
        raise IngestError("not a PDF (missing %PDF- header)")


def _printed_label(text: str) -> str | None:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    for cand in (lines[:2] + lines[-2:]) if lines else []:
        if re.fullmatch(r"\d{1,4}", cand) or re.fullmatch(r"F\s?-\s?\d{1,4}", cand):
            return cand.replace(" ", "")
    return None


class DocumentIndex:
    """Page texts of one registered document, plus the PDF handle for rendering evidence."""

    def __init__(self, record: DocumentRecord, pages: list[PageText], path: Path):
        self.record = record
        self.pages = pages
        self.path = path
        self._norm = None

    def text(self, pdf_page: int) -> str:
        if 1 <= pdf_page <= len(self.pages):
            return self.pages[pdf_page - 1].text
        return ""

    def printed(self, pdf_page: int | None) -> str | None:
        if pdf_page and 1 <= pdf_page <= len(self.pages):
            return self.pages[pdf_page - 1].printed
        return None

    def pdf_for_printed(self, printed: str) -> int | None:
        for p in self.pages:
            if p.printed == str(printed):
                return p.pdf
        return None

    def open(self) -> pymupdf.Document:
        return pymupdf.open(self.path)


def ingest_pdf(path: Path, *, doc_id: str, doc_type: str = "RHP", tier: int = 1, version_date=None,
               source_owner=None, confidentiality: str = "public", use_cache: bool = True) -> DocumentIndex:
    b = path.read_bytes()
    validate_pdf_bytes(b)
    digest = sha256_bytes(b)
    cache = CACHE_DIR / f"{digest}.pages.json"
    engine = ocr_available()
    pages: list[PageText]
    ocr_pages: list[int] = []
    no_ocr: list[int] = []
    capped: list[int] = []
    if use_cache and cache.exists():
        raw = json.loads(cache.read_text(encoding="utf-8"))
        pages = [PageText(**p) for p in raw["pages"]]
        ocr_pages = raw.get("ocr_pages", [])
        no_ocr = raw.get("needs_ocr_unavailable", [])
        capped = raw.get("ocr_capped_pages", [])
    else:
        try:
            doc = pymupdf.open(stream=b, filetype="pdf")
        except Exception as e:  # corrupt or encrypted file
            raise IngestError(f"cannot open PDF: {e}") from None
        if doc.needs_pass:
            raise IngestError("PDF is password protected")
        if doc.page_count > MAX_PAGES:
            raise IngestError(f"PDF has {doc.page_count} pages; limit is {MAX_PAGES}")
        pages = []
        ocr_started = None
        for i, pg in enumerate(doc):
            t = pg.get_text("text", sort=False)
            src = "text-layer"
            if len(re.sub(r"\s", "", t)) < LOW_TEXT_CHARS:
                over_budget = ocr_started is not None and time.monotonic() - ocr_started > OCR_BUDGET_S
                if engine and (len(ocr_pages) >= OCR_MAX_PAGES or over_budget):
                    capped.append(i + 1)
                    no_ocr.append(i + 1)
                    src = "none"
                elif engine:
                    ocr_started = ocr_started or time.monotonic()
                    try:
                        tp = pg.get_textpage_ocr(language="eng", dpi=OCR_DPI, full=True)
                        t = pg.get_text("text", textpage=tp)
                        src = "ocr"
                        ocr_pages.append(i + 1)
                    except Exception:
                        no_ocr.append(i + 1)
                        src = "none"
                else:
                    no_ocr.append(i + 1)
                    src = "none"
            pages.append(PageText(pdf=i + 1, printed=None, text=t, source=src))
        doc.close()

    # Printed page labels: take each page's own label when it has one; otherwise infer it from the
    # dominant offset. Pages whose own label disagrees with the dominant offset (front matter,
    # financial statements numbered F-1...) are recorded, so citations stay exact.
    n = len(pages)
    offsets = Counter()
    own = {}
    for p in pages:
        lab = _printed_label(p.text)
        if lab and lab.isdigit() and int(lab) > n:     # a year or an amount on its own line, not a page number
            lab = None
        own[p.pdf] = lab
        if lab and lab.isdigit():
            offsets[p.pdf - int(lab)] += 1
    offset = offsets.most_common(1)[0][0] if offsets else 0
    mismatch = []
    for p in pages:
        lab = own.get(p.pdf)
        inferred = p.pdf - offset
        if lab and (not lab.isdigit() or int(lab) == inferred):
            p.printed = lab
        else:
            if lab:
                mismatch.append(p.pdf)                    # own label disagrees: cite by PDF page, never guess
            p.printed = str(inferred) if inferred > 0 and not lab else None

    if use_cache:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps({"pages": [asdict(p) for p in pages], "ocr_pages": ocr_pages,
                                     "needs_ocr_unavailable": no_ocr, "ocr_capped_pages": capped}, ensure_ascii=False), encoding="utf-8")

    rec = DocumentRecord(
        doc_id=doc_id, file_name=path.name, doc_type=doc_type, tier=tier,
        version_date=str(version_date) if version_date else None, source_owner=source_owner,
        confidentiality=confidentiality, sha256=digest, size_bytes=len(b), page_count=len(pages),
        page_offset=offset, ingested_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        ocr_engine=engine, ocr_pages=ocr_pages, needs_ocr_unavailable=no_ocr, label_mismatch_pages=mismatch,
        ocr_capped_pages=capped)
    return DocumentIndex(rec, pages, path)
