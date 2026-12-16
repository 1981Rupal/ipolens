"""Masking of personal data before any text leaves the deterministic core.

RHPs are public, but they still contain personal identifiers (PAN, e-mail, phone numbers of
company secretaries and lead-manager contacts). None of it is needed to extract financial fields,
so it is masked before text is sent to any LLM, in line with the DPDP Act's data-minimisation
principle. Financial figures are never touched: the patterns only match identifier shapes.
"""
from __future__ import annotations

import re

_PATTERNS = [
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("AADHAAR", re.compile(r"\b\d{4}\s\d{4}\s\d{4}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("PHONE", re.compile(r"(?:\+91[\s-]?)\d{2,5}[\s-]?\d{3,5}[\s-]?\d{3,5}(?:\s*/\s*\d{3,5})?")),
    ("DIN", re.compile(r"\bDIN[:\s]+\d{8}\b", re.I)),
]


def mask_pii(text: str) -> tuple[str, dict[str, int]]:
    counts: dict[str, int] = {}
    for label, rx in _PATTERNS:
        text, n = rx.subn(f"[{label}]", text)
        if n:
            counts[label] = counts.get(label, 0) + n
    return text, counts


def mask_value(v, clearance_ok: bool):
    """Values from documents above the viewer's clearance are replaced, not dropped, so the
    reviewer can see that a value exists without seeing it."""
    return v if clearance_ok else "■■■ (restricted)"
