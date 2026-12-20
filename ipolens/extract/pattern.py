"""M2 · Reader A: the deterministic pattern reader (code, no AI).

Reads fields with the patterns declared in config/fields.yaml:
  table_row  a row of a restated summary table, mapped to periods by column, with header and unit checks
  regex      a pattern on anchored pages; every mention found is compared ("mentions agree")
  regex_all  all matches inside a section, joined (e.g. the list of lead managers)
  classify   first rule whose pattern matches decides a categorical value
Each value comes back with the PDF page and a verbatim excerpt, so M3 can verify it exactly as it
verifies an LLM answer. Reader A and the LLM reader are independent, so agreement between them is
real evidence and disagreement becomes a reviewer exception.
"""
from __future__ import annotations

import re
from typing import Any

from ..core.config import Registry
from ..core.numbers import is_number_token, jsonable, norm_ws, parse_date, parse_number
from ..ingest.pdf import DocumentIndex
from ..ingest.router import BM25Router

READER = "pattern"


def _collapse(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _norm_label(s: str) -> str:
    s = s.strip().lstrip("-–•·").strip()
    s = re.sub(r"^\((?:[ivx]{1,4}|[a-h]|\d{1,2})\)\s+", "", s, flags=re.I)   # list numbering: "(ii) Trade receivables"
    s = re.sub(r"\s*(\(\d+\)|\*|#)+\s*$", "", s)
    return re.sub(r"\s+", " ", s).lower()


def _base_record(fdef: dict, reg: Registry) -> dict:
    return {"key": fdef["key"], "label": fdef["label"], "group": fdef["group"], "unit": fdef["unit"],
            "period": fdef.get("period", "-"), "critical": bool(fdef.get("critical")), "list": fdef.get("list"),
            "value": None, "pdf_page": None, "rhp_page": None, "excerpt": "", "doc_id": "rhp",
            "source": "RHP", "tier": 1, "reader": READER, "method": "", "notes": [], "mentions": []}


def _coerce(raw: str, unit: str, transform: str | None = None) -> Any:
    raw = raw.strip()
    if unit == "date":
        return parse_date(raw)
    if unit == "text":
        if transform == "title":
            return _title(raw)
        if transform == "names":
            parts = re.split(r",\s*|\s+AND\s+", raw)
            return "; ".join(_title(p) for p in parts if p.strip())
        return _collapse(raw)
    d = parse_number(raw)
    return jsonable(d) if d is not None else None


def _title(s: str) -> str:
    small = {"and", "of", "the"}
    words = _collapse(s).split(" ")
    return " ".join(w.lower() if (i and w.lower() in small) else w[:1].upper() + w[1:].lower() if w.isupper() else w
                    for i, w in enumerate(words)).replace("’S", "’s")


class PatternReader:
    def __init__(self, reg: Registry, doc: DocumentIndex, router: BM25Router | None = None):
        self.reg, self.doc = reg, doc
        self.router = router or BM25Router(doc)
        self._rows: dict[tuple, dict] = {}
        self.log: list[str] = []

    # ------------------------------------------------------------------ tables
    def _table_pages(self, tdef: dict) -> list[int]:
        return self.router.pages_with_all([tdef["anchor"]])

    def _read_row(self, table_id: str, row: str, match: str) -> dict:
        ck = (table_id, row, match)
        if ck in self._rows:
            return self._rows[ck]
        tdef = self.reg.tables[table_id]
        target = _norm_label(row)
        ncols = max(p.column for p in self.reg.periods.periods)
        found: list[dict] = []
        for start in self._table_pages(tdef):
            for pg in range(start, min(start + 1 + int(tdef.get("continues", 0)), len(self.doc.pages) + 1)):
                lines = self.doc.text(pg).splitlines()
                for i, ln in enumerate(lines):
                    lab = _norm_label(ln)
                    if not lab:
                        continue
                    ok = lab == target if match == "exact" else lab.startswith(target)
                    if not ok:
                        continue
                    vals, raw, cont = [], [ln.strip()], 0
                    for nxt in lines[i + 1:]:
                        t = nxt.strip()
                        if not t:
                            continue
                        toks = t.split()
                        if all(is_number_token(x) for x in toks):
                            vals.extend(toks)
                            raw.append(t)
                            if len(vals) >= ncols:
                                break
                        elif not vals and cont < 2 and len(t) < 60:
                            cont += 1          # label wrapped onto the next line
                            raw.append(t)
                        else:
                            break
                    if len(vals) >= ncols:
                        found.append({"pdf_page": pg, "values": vals[:ncols], "excerpt": " ".join(raw),
                                      "anchor_page": start, "line": i})
                        break
                if found and found[-1]["anchor_page"] == start:
                    break
        res: dict = {"status": "not_found"} if not found else {"status": "ok", **found[0]}
        if found:
            res["header_ok"], res["unit_ok"], res["unit_note"] = self._check_table_context(tdef, found[0])
            distinct = {tuple(f["values"]) for f in found}
            res["mentions"] = [{"pdf_page": f["pdf_page"], "values": f["values"]} for f in found]
            res["mentions_agree"] = len(distinct) == 1
        self._rows[ck] = res
        return res

    def _check_table_context(self, tdef: dict, hit: dict) -> tuple[bool, bool, str]:
        page = self.doc.text(hit["anchor_page"])
        if hit["pdf_page"] != hit["anchor_page"]:
            page = page + "\n" + self.doc.text(hit["pdf_page"])
        head = norm_ws(page.split(tdef["anchor"])[1][:600] if tdef["anchor"] in page else page[:1500])
        header_ok = all(all(norm_ws(h) in head for h in p.header) for p in self.reg.periods.periods)
        marker = tdef.get("unit_marker")
        unit_ok, note = True, ""
        if marker:
            # one unit, several house styles: "in ₹ million", "₹ in millions", ... (config lists the accepted spellings)
            markers = [marker] if isinstance(marker, str) else list(marker)
            if any(norm_ws(m) in norm_ws(page) for m in markers):
                unit_ok = True
            else:
                unit_ok = False
                other = [u for u in ("₹ crore", "₹ in crore", "₹ lakh", "₹ in lakh", "rs. in lakhs") if norm_ws(u) in norm_ws(page)]
                note = f"expected '{markers[0]}' but page states {other}" if other else f"unit marker '{markers[0]}' not found"
        return header_ok, unit_ok, note

    def _table_field(self, fdef: dict, spec: dict) -> dict:
        rec = _base_record(fdef, self.reg)
        r = self._read_row(spec["table"], spec["row"], spec.get("match", "exact"))
        rec["method"] = f"table row '{spec['row']}' in {spec['table']}"
        if r["status"] != "ok":
            rec["notes"].append("row not found in table")
            return rec
        col = fdef.get("column")
        raw = r["values"][col - 1]
        rec["value"] = _coerce(raw, fdef["unit"])
        rec["pdf_page"] = r["pdf_page"]
        rec["rhp_page"] = self.doc.printed(r["pdf_page"])
        rec["excerpt"] = r["excerpt"][:300]
        rec["column_raw"] = raw
        if not r["header_ok"]:
            rec["notes"].append("column-to-period mapping not confirmed by table header")
        if not r["unit_ok"]:
            rec["notes"].append("unit: " + r["unit_note"])
        if not r["mentions_agree"]:
            rec["notes"].append("table appears more than once with different values")
        rec["checks_extra"] = {"header_ok": r["header_ok"], "unit_ok": r["unit_ok"], "mentions_agree": r["mentions_agree"]}
        return rec

    # ------------------------------------------------------------------ regex
    def _pages_for(self, spec: dict) -> list[int]:
        if spec.get("pages"):
            return [p for p in spec["pages"] if p <= len(self.doc.pages)]
        if spec.get("anchors"):
            return self.router.pages_with_all(spec["anchors"])
        return list(range(1, len(self.doc.pages) + 1))

    def _scope_text(self, pg: int, spec: dict, multiline: bool) -> str:
        t = self.doc.text(pg)
        if not multiline:
            t = _collapse(t)
        sec = spec.get("section")
        if sec:
            lo = t.lower()
            a = lo.find(sec[0].lower())
            if a < 0:
                return ""
            b = lo.find(sec[1].lower(), a + len(sec[0])) if len(sec) > 1 else -1
            t = t[a: b if b > 0 else None]
        return t

    def _regex_field(self, fdef: dict, specs: list[dict]) -> dict:
        rec = _base_record(fdef, self.reg)
        mentions = []
        for si, spec in enumerate(specs):
            if spec["type"] not in ("regex", "regex_all", "classify"):
                continue
            pages = self._pages_for(spec)
            if spec["type"] == "classify":
                for pg in pages:
                    t = _collapse(self.doc.text(pg))
                    for rule in spec["rules"]:
                        m = re.search(rule["regex"], t, re.S)
                        if m:
                            mentions.append({"pdf_page": pg, "value": rule["value"], "excerpt": m.group(0)[:400], "spec": si,
                                             "evidence_regex": rule["regex"]})
                            break
                    if mentions:
                        break
                continue
            multiline = "(?m)" in spec["regex"]
            for pg in pages:
                t = self._scope_text(pg, spec, multiline)
                if not t:
                    continue
                if spec["type"] == "regex_all":
                    vals = []
                    for m in re.finditer(spec["regex"], t):
                        v = _collapse(m.group(1))
                        if v not in vals:
                            vals.append(v)
                    if vals:
                        ex = _collapse(t)[:300]
                        mentions.append({"pdf_page": pg, "value": spec.get("join", "; ").join(vals), "excerpt": ex, "spec": si})
                        break
                    continue
                for m in re.finditer(spec["regex"], t, re.S):
                    if spec.get("format"):
                        raw = spec["format"].format(**{k: _collapse(v or "") for k, v in m.groupdict().items()})
                    else:
                        raw = m.group(1)
                    val = _coerce(raw, fdef["unit"], spec.get("transform"))
                    flat = _collapse(t)
                    span = _collapse(m.group(0))
                    k = flat.find(span[:40])
                    ex = flat[max(0, k - 60): k + len(span) + 40] if k >= 0 else span
                    mentions.append({"pdf_page": pg, "value": val, "excerpt": ex[:300], "spec": si})
                    break
        rec["method"] = "pattern: " + ", ".join(sorted({s["type"] for s in specs}))
        if not mentions:
            rec["notes"].append("pattern not matched on routed pages")
            return rec
        first = mentions[0]
        rec.update(value=first["value"], pdf_page=first["pdf_page"], rhp_page=self.doc.printed(first["pdf_page"]),
                   excerpt=first["excerpt"])
        if first.get("evidence_regex"):
            rec["evidence_regex"] = first["evidence_regex"]      # a classification, verified by its rule, not as a quote
        distinct = {norm_ws(str(m["value"])) for m in mentions}
        rec["mentions"] = [{"pdf_page": m["pdf_page"], "value": m["value"]} for m in mentions]
        rec["checks_extra"] = {"mentions_agree": len(distinct) == 1, "mention_count": len(mentions)}
        if len(distinct) > 1:
            rec["notes"].append("mentions disagree: " + "; ".join(f"p.{self.doc.printed(m['pdf_page'])}={m['value']}" for m in mentions))
        return rec

    # ------------------------------------------------------------------ peer table
    def read_peers(self) -> tuple[list[dict], dict[str, dict]]:
        """Discover the listed-peer table and emit one field per peer and configured column."""
        peers, fields = [], {}
        la = self.reg.periods.aliases().get("LA") or "-"
        for tid, spec in (self.reg.peer_tables or {}).items():
            pages = self.router.pages_with_all([spec["anchor"]])
            for pg in pages:
                t = _collapse(self.doc.text(pg))
                a = t.find(spec["anchor"])
                b = t.find(spec.get("end", "￿"), a + 1)
                sect = t[a: b if b > 0 else None]
                rows = list(re.finditer(spec["row_regex"], sect))
                if len(rows) < 2:
                    continue
                for m in rows:
                    name = _collapse(m.group("name"))
                    cols = m.group("cols").split()
                    row = {"name": name, "basis": m.group("basis"), "pdf_page": pg, "rhp_page": self.doc.printed(pg),
                           "is_issuer": name == spec.get("issuer_row"), "excerpt": _collapse(m.group(0))[:300]}
                    for cname, raw in zip(spec["columns"], cols):
                        d = parse_number(raw) if raw.upper() != "NA" else None
                        row[cname] = jsonable(d) if d is not None else None
                    peers.append(row)
                    if row["is_issuer"]:
                        continue
                    slug = re.sub(r"[^a-z0-9]", "", name.split()[0].lower())
                    for cname, em in (spec.get("emit") or {}).items():
                        key = em["key"].format(slug=slug)
                        fields[key] = {"key": key, "label": em["label"].format(name=name), "group": em.get("group", "valuation"),
                                       "unit": em.get("unit", "x"), "period": la, "critical": bool(em.get("critical")),
                                       "value": row.get(cname), "pdf_page": pg, "rhp_page": self.doc.printed(pg),
                                       "excerpt": row["excerpt"], "doc_id": "rhp", "source": "RHP", "tier": 1,
                                       "reader": READER, "method": f"peer table '{tid}' column {cname}", "notes": [],
                                       "mentions": [], "dynamic": True}
                break
        return peers, fields

    # ------------------------------------------------------------------ public
    def read(self, keys: list[str] | None = None) -> dict[str, dict]:
        out = {}
        for key, fdef in self.reg.fields.items():
            if keys and key not in keys:
                continue
            specs = fdef.get("pattern") or []
            if not specs:
                rec = _base_record(fdef, self.reg)
                rec["notes"].append("no deterministic pattern configured")
                out[key] = rec
                continue
            if specs[0]["type"] == "table_row":
                out[key] = self._table_field(fdef, specs[0])
            else:
                out[key] = self._regex_field(fdef, specs)
        if not keys:
            self.peers, peer_fields = self.read_peers()
            out.update(peer_fields)
        return out
