"""M1 · Page router: BM25 over page text, with exact-phrase boosts.

The LLM never sees the whole 554-page document. The router picks a handful of pages per field
group, which keeps prompts small, cheap and auditable (the routed pages are logged per call).
A vector index (pgvector) can be added behind the same interface; BM25 alone is deterministic,
needs no model, and works inside an air-gapped perimeter.
"""
from __future__ import annotations

import math
import re
from collections import Counter

from .pdf import DocumentIndex

_TOK = re.compile(r"[a-z0-9]+")


def tokens(s: str) -> list[str]:
    return _TOK.findall(s.lower())


class BM25Router:
    def __init__(self, doc: DocumentIndex, k1: float = 1.4, b: float = 0.75):
        self.doc = doc
        self.k1, self.b = k1, b
        self.tf = [Counter(tokens(p.text)) for p in doc.pages]
        self.len = [sum(c.values()) for c in self.tf]
        self.avg = (sum(self.len) / len(self.len)) if self.len else 1
        df = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(self.tf)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}
        self.lower = [re.sub(r"\s+", " ", p.text.lower()) for p in doc.pages]

    def score(self, query_terms: list[str], phrases: list[str]) -> list[tuple[int, float]]:
        out = []
        for i, tf in enumerate(self.tf):
            s = 0.0
            for t in query_terms:
                f = tf.get(t, 0)
                if f:
                    s += self.idf.get(t, 0) * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * self.len[i] / self.avg))
            for ph in phrases:
                if ph.lower() in self.lower[i]:
                    s += 8.0      # an exact section title is much stronger evidence than word overlap
            if s > 0:
                out.append((i + 1, s))
        return sorted(out, key=lambda x: -x[1])

    def route(self, phrases: list[str], extra_terms: list[str] | None = None, k: int = 4,
              fixed: list[int] | None = None, follow: int = 0) -> list[int]:
        q = [t for ph in phrases for t in tokens(ph)] + [t for e in (extra_terms or []) for t in tokens(e)]
        ranked = self.score(q, phrases)
        pick: list[int] = [p for p in (fixed or []) if 1 <= p <= len(self.doc.pages)]
        for pdf, _ in ranked:
            if len(pick) >= k + len(fixed or []):
                break
            if pdf not in pick:
                pick.append(pdf)
                for j in range(1, follow + 1):  # tables often continue on the next page
                    if pdf + j <= len(self.doc.pages) and pdf + j not in pick:
                        pick.append(pdf + j)
        return sorted(pick)

    def pages_with_all(self, anchors: list[str]) -> list[int]:
        a = [re.sub(r"\s+", " ", x.lower()) for x in anchors]
        return [i + 1 for i, t in enumerate(self.lower) if all(x in t for x in a)]
