"""Fixer D · ingest: OCR is bounded (pages, dpi, time); pages beyond the cap are reported, never dropped."""
import pymupdf
import pytest


def _blank_pdf(path, n):
    d = pymupdf.open()
    for _ in range(n):
        d.new_page()
    d.save(path)
    d.close()


@pytest.fixture
def fake_ocr(monkeypatch):
    from ipolens.ingest import pdf as P
    calls = []

    def ocr(self, language="eng", dpi=None, full=False):
        calls.append(dpi)
        return self.get_textpage()

    monkeypatch.setattr(P, "ocr_available", lambda: "tesseract")
    monkeypatch.setattr(pymupdf.Page, "get_textpage_ocr", ocr)
    return calls


def test_ocr_page_cap(tmp_path, monkeypatch, fake_ocr):
    from ipolens.ingest import pdf as P
    monkeypatch.setattr(P, "OCR_MAX_PAGES", 2)
    _blank_pdf(tmp_path / "scan.pdf", 5)
    idx = P.ingest_pdf(tmp_path / "scan.pdf", doc_id="rhp", use_cache=False)
    r = idx.record
    assert r.ocr_pages == [1, 2] and r.ocr_capped_pages == [3, 4, 5]
    assert r.needs_ocr_unavailable == [3, 4, 5]                 # surfaced as an OCR exception for the reviewer
    assert len(fake_ocr) == 2 and set(fake_ocr) == {P.OCR_DPI}


def test_ocr_time_budget(tmp_path, monkeypatch, fake_ocr):
    from ipolens.ingest import pdf as P
    monkeypatch.setattr(P, "OCR_MAX_PAGES", 100)
    monkeypatch.setattr(P, "OCR_BUDGET_S", -1.0)               # budget already spent after the first OCR page
    _blank_pdf(tmp_path / "scan.pdf", 4)
    r = P.ingest_pdf(tmp_path / "scan.pdf", doc_id="rhp", use_cache=False).record
    assert r.ocr_pages == [1] and r.ocr_capped_pages == [2, 3, 4]


def test_ocr_dpi_is_clamped():
    from ipolens.ingest import pdf as P
    assert 100 <= P.OCR_DPI <= 300


def test_rejects_non_pdf_and_encrypted(tmp_path):
    from ipolens.ingest import pdf as P
    with pytest.raises(P.IngestError):
        P.validate_pdf_bytes(b"MZ\x90\x00 not a pdf")
    d = pymupdf.open()
    d.new_page()
    d.save(tmp_path / "enc.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="o", user_pw="u")
    with pytest.raises(P.IngestError):
        P.ingest_pdf(tmp_path / "enc.pdf", doc_id="rhp", use_cache=False)
