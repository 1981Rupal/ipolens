"""Where the shares will list, read from the RHP's own LISTING paragraph (cover pages), so the IC note
can cite a page for "Exchanges / board" instead of the case configuration."""
from __future__ import annotations

import re

from ..ingest.pdf import DocumentIndex

_STMT = re.compile(r"proposed to be listed on\s+(.{0,320})", re.I)
_EXCH = [("NSE", re.compile(r"\bNSE\b|National Stock Exchange", re.I)), ("BSE", re.compile(r"\bBSE\b|Bombay Stock Exchange", re.I))]
_SME = re.compile(r"SME\s+Platform|\bEmerge\b|BSE\s+SME|SME\s+Exchange", re.I)


def read_listing(doc: DocumentIndex, pages: int = 6) -> dict:
    for n in range(1, min(pages, len(doc.pages)) + 1):
        flat = re.sub(r"\s+", " ", doc.text(n))
        m = _STMT.search(flat)
        if not m:
            continue
        tail = m.group(1)
        found = [name for name, rx in _EXCH if rx.search(tail)]
        if not found:
            continue                       # e.g. "proposed to be listed on the Stock Exchanges." with no names: keep looking
        start = max(0, m.start() - 40)
        excerpt = flat[start: m.end()][:360]
        return {"status": "ok", "pdf_page": n, "rhp_page": doc.printed(n), "excerpt": excerpt, "exchanges": found,
                "board_hint": "sme" if _SME.search(tail) else "mainboard"}
    return {"status": "not_found", "exchanges": [], "detail": "no 'proposed to be listed on' statement naming an exchange on the cover pages"}
