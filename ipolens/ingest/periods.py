"""Detects the reporting periods of a new RHP from the header of its restated P&L summary.

'For the period ended June 30, 2026 | For the year ended March 31, 2026 2025 2024' becomes
Q1FY27 (3-month stub), FY26, FY25, FY24, in column order. Bare years inherit the month and day
before them. The financial-year end is the most common month-day; other dates are stubs.
This is what lets a brand-new IPO run with no hand-written configuration.
"""
from __future__ import annotations

import re
from collections import Counter

from .pdf import DocumentIndex

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
DATE = re.compile(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(\d{4})|\b(20\d{2})\b")


def detect_periods(doc: DocumentIndex, anchor: str = "Summary of restated consolidated statement of profit and loss",
                   first_row: str = "Revenue from Operations") -> list[dict]:
    for p in doc.pages:
        t = re.sub(r"\s+", " ", p.text)
        a = t.lower().find(anchor.lower())
        if a < 0:
            continue
        b = t.lower().find(first_row.lower(), a)
        if b < 0 or b - a > 800:
            continue
        head = t[a + len(anchor): b]
        seq, md = [], None
        for m in DATE.finditer(head):
            if m.group(1):
                md = (MONTHS.index(m.group(1).lower()) + 1, int(m.group(2)))
                seq.append((md, int(m.group(3)), True))
            elif md:
                seq.append((md, int(m.group(4)), False))
        if len(seq) < 2:
            continue
        fye = Counter(s[0] for s in seq).most_common(1)[0][0]
        out = []
        for i, ((mon, day), year, explicit) in enumerate(seq, start=1):
            fy = year + 1 if mon > fye[0] else year
            yy = str(fy)[-2:]
            if (mon, day) == fye:
                pid, typ, months = f"FY{yy}", "annual", 12
            else:
                months = (mon - fye[0]) % 12
                pid = {3: "Q1", 6: "H1", 9: "9M"}.get(months, f"{months}M") + f"FY{yy}"
                typ = "stub"
            header = [f"{MONTHS[mon - 1].title()} {day}", str(year)] if explicit else [str(year)]
            out.append({"id": pid, "type": typ, "months": months, "end": f"{year:04d}-{mon:02d}-{day:02d}", "column": i, "header": header})
        return out
    return []
