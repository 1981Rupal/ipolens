"""The number guard: every number in AI-written text must match a verified fact or a computed metric.

Strict by design:
  * only verified facts (verified / corrected / accepted) and metrics computed from them count;
  * only explicit unit conversions are allowed: ₹ mn ↔ ₹ Cr (÷10 / ×10) and share counts in lakh,
    million or crore; the sign may be dropped ("a loss of 177.37"); nothing else is scaled;
  * the tolerance is half a unit of the last printed digit (852 matches 852.18, 852.2 does not match 852.31);
  * a four-digit number is treated as a year only when it is printed like one (1990-2040, no comma, no
    decimals, no currency before it, no unit or % after it); integers below 10 are counts ("three years").
A number that matches nothing is blocked and raised as a high-severity exception.
"""
from __future__ import annotations

import re
from decimal import Decimal

from ..core.numbers import to_decimal

NUM = re.compile(r"(?<![A-Za-z\d.,])(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\d])")
_CURRENCY_BEFORE = re.compile(r"(₹|rs\.?|inr|usd|\$)\s*$", re.I)
_UNIT_AFTER = re.compile(r"^\s*(%|x\b|×|cr\b|crore|mn\b|million|lakh|bn\b|billion|shares)", re.I)

CONVERSIONS = {
    "INR mn": (Decimal(1), Decimal("0.1")),                 # ₹ mn, and the same amount in ₹ Cr
    "INR Cr": (Decimal(1), Decimal(10)),                    # ₹ Cr, and the same amount in ₹ mn
    "shares": (Decimal(1), Decimal("1e-5"), Decimal("1e-6"), Decimal("1e-7")),   # count, lakh, million, crore
    "lots": (Decimal(1),),
}


def allowed_numbers(values) -> list[Decimal]:
    """`values`: (value, unit) pairs, or bare values (taken exactly as printed, no conversions)."""
    out: list[Decimal] = []
    for item in values:
        v, unit = item if isinstance(item, tuple) else (item, None)
        d = to_decimal(v) if not isinstance(v, str) or re.fullmatch(r"-?[\d.,]+", v or "") else None
        if d is None:
            continue
        for f in CONVERSIONS.get(unit or "", (Decimal(1),)):
            out.append(abs(d) * f)
    return out


def _is_year(raw: str, text: str, start: int, end: int) -> bool:
    if not re.fullmatch(r"(19[9]\d|20[0-4]\d)", raw):
        return False
    return not _CURRENCY_BEFORE.search(text[max(0, start - 6):start]) and not _UNIT_AFTER.search(text[end:end + 10])


def unsupported_numbers(text: str, allowed: list[Decimal]) -> list[str]:
    bad = []
    for m in NUM.finditer(text):
        raw = m.group(1)
        n = Decimal(raw.replace(",", ""))
        if n < 10 and n == n.to_integral_value() and "." not in raw:
            continue                      # counts and ordinals ("three years", "2 lead managers")
        if _is_year(raw, text, m.start(1), m.end(1)):
            continue                      # calendar / fiscal years printed as years
        dp = len(raw.split(".")[1]) if "." in raw else 0
        tol = Decimal("0.5") * Decimal(10) ** -dp
        if not any(abs(a - n) <= tol for a in allowed):
            bad.append(raw)
    return bad
