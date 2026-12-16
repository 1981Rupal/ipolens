"""The number guard: every number in AI-written text must match a verified fact or a computed metric.

Numbers are compared after allowing for the unit changes a writer legitimately makes
(₹ mn ↔ ₹ Cr, sign dropped for "a loss of", rounding to the printed precision). Years, period
labels (FY26, Q1) and small counts are ignored. A number that matches nothing is blocked and
raised as a high-severity exception.
"""
from __future__ import annotations

import re
from decimal import Decimal

from ..core.numbers import to_decimal

NUM = re.compile(r"(?<![A-Za-z\d.,])(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\d])")


def allowed_numbers(values) -> list[Decimal]:
    out = []
    for v in values:
        d = to_decimal(v) if not isinstance(v, str) or re.fullmatch(r"-?[\d.,]+", v or "") else None
        if d is None:
            continue
        for x in (d, abs(d)):
            out += [x, x / 10, x * 10, x / 100, x * 100]
    return out


def unsupported_numbers(text: str, allowed: list[Decimal]) -> list[str]:
    bad = []
    for m in NUM.finditer(text):
        raw = m.group(1)
        n = Decimal(raw.replace(",", ""))
        if n < 10 and n == n.to_integral_value():
            continue                      # counts and ordinals ("three years", "2 lead managers")
        if 2000 <= n <= 2035 and n == n.to_integral_value():
            continue                      # calendar / fiscal years
        dp = len(raw.split(".")[1]) if "." in raw else 0
        tol = max(Decimal("0.5") * Decimal(10) ** -dp, abs(n) * Decimal("0.0005"))
        if not any(abs(abs(a) - n) <= tol for a in allowed):
            bad.append(raw)
    return bad
