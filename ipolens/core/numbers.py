"""Number handling for Indian offer documents.

RHP tables mix Indian grouping (2,76,101.10), Western grouping (57,282,100), negatives in
brackets ((177.37)), a dash for zero, and units in ₹ million or ₹ crore. Every conversion here is
exact (Decimal), so nothing is rounded before a calculation.
"""
from __future__ import annotations

import datetime as dt
import re
import decimal
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, ROUND_HALF_UP, getcontext

# One explicit arithmetic context for every calculation. Decimal contexts are thread-local, so the
# context is pinned (a) as the template for new threads and (b) explicitly around each computation:
# the same inputs give bit-identical results on any thread, worker or machine.
DEC_CTX = decimal.Context(prec=34, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999,
                          traps=[decimal.InvalidOperation, decimal.DivisionByZero, decimal.Overflow])
decimal.DefaultContext.prec = 34
decimal.DefaultContext.rounding = ROUND_HALF_EVEN
getcontext().prec = 34

_NUM_TOKEN = re.compile(r"^\(?-?₹?\s*[\d,]+(?:\.\d+)?\)?%?$")
_DASHES = {"-", "–", "—", "nil", "Nil", "NIL"}
MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december"]


def norm_ws(s: str | None) -> str:
    """Collapse all whitespace and unify quotes; used for robust text comparisons."""
    s = str(s or "")
    s = s.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", "", s).lower()


def is_number_token(tok: str) -> bool:
    tok = tok.strip()
    return tok in _DASHES or bool(_NUM_TOKEN.match(tok))


def parse_number(tok: str | int | float | Decimal | None) -> Decimal | None:
    """Parse one RHP number token. '(177.37)' -> -177.37, '-' -> 0, '2,76,101.10' -> 276101.10."""
    if tok is None:
        return None
    if isinstance(tok, Decimal):
        return tok
    if isinstance(tok, bool):
        return None
    if isinstance(tok, (int, float)):
        return Decimal(str(tok))
    s = str(tok).strip()
    if s in _DASHES:
        return Decimal(0)
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace("₹", "").replace(",", "").replace("%", "").strip()
    if s.startswith("-"):
        neg, s = True, s[1:]
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def to_decimal(v) -> Decimal | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    return parse_number(str(v))


def group_indian(int_part: str) -> str:
    if len(int_part) <= 3:
        return int_part
    head, tail = int_part[:-3], int_part[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return ",".join(parts + [tail])


def group_western(int_part: str) -> str:
    return f"{int(int_part):,}"


def fmt_fixed(v: Decimal, dp: int) -> str:
    q = Decimal(1).scaleb(-dp) if dp else Decimal(1)
    return str(abs(v).quantize(q, rounding=ROUND_HALF_UP))


def fmt_indian(v, dp: int = 2) -> str:
    """Indian grouping for display: 12174046 -> 1,21,74,046. Display only, never for calculation."""
    d = to_decimal(v)
    if d is None:
        return "—"
    s = fmt_fixed(d, dp)
    ip, _, fp = s.partition(".")
    out = group_indian(ip) + ("." + fp if fp else "")
    return ("−" if d < 0 else "") + out


def number_variants(v) -> list[str]:
    """All the ways a number may be printed in an RHP (used to find it inside an excerpt or on a page)."""
    d = to_decimal(v)
    if d is None:
        return []
    a = abs(d)
    out: set[str] = set()
    for dp in (0, 1, 2):
        if dp < 2 and a != a.quantize(Decimal(1).scaleb(-dp) if dp else Decimal(1)):
            continue
        s = fmt_fixed(a, dp)
        ip, _, fp = s.partition(".")
        tail = "." + fp if fp else ""
        out.update({ip + tail, group_indian(ip) + tail, group_western(ip) + tail})
    return sorted(out, key=len, reverse=True)


def parse_date(s: str | None) -> str | None:
    """'October 14, 2026' / '14 October 2026' / '2026-10-14' -> '2026-10-14'."""
    if not s:
        return None
    s = str(s).strip().replace(",", " ")
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
    if m:
        return s
    m = re.match(r"^([A-Za-z]+)\s+(\d{1,2})\s+(\d{4})$", re.sub(r"\s+", " ", s))
    if m and m.group(1).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS.index(m.group(1).lower()) + 1, int(m.group(2))).isoformat()
    m = re.match(r"^(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})$", re.sub(r"\s+", " ", s))
    if m and m.group(2).lower() in MONTHS:
        return dt.date(int(m.group(3)), MONTHS.index(m.group(2).lower()) + 1, int(m.group(1))).isoformat()
    return None


def norm_text(s: str | None) -> str:
    """Lower-case, quotes unified, whitespace collapsed to single spaces (token boundaries kept)."""
    s = str(s or "")
    s = s.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"').replace("−", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


def number_in_text(d: Decimal, text: str) -> bool:
    """A number is 'in' a text only as a whole token: 1000 is not inside 1,000.41, and 83 is not
    inside 360.08 3,626.48. Whitespace inside a printed number is tolerated (PDF text layers split
    '3,626. 48') only right after a separator, so it never joins two numbers."""
    t = norm_text(text)
    for v in number_variants(d):
        pat = "".join(re.escape(ch) + (r"\s?" if ch in ",." else "") for ch in v)
        if re.search(r"(?<![\d.,])" + pat + r"(?![\d]|[.,]\d)", t):
            return True
    return False


def date_in_text(iso: str, text: str) -> bool:
    """Day, month and year must all be present, in a common printed form."""
    t = norm_text(text)
    y, mth, d = iso.split("-")
    mon, day = MONTHS[int(mth) - 1], str(int(d))
    forms = [rf"{mon}\s*0?{day}(?!\d)(?:st|nd|rd|th)?\s*,?\s*{y}", rf"(?<!\d)0?{day}(?:st|nd|rd|th)?\s*{mon}\s*,?\s*{y}",
             rf"(?<!\d){y}-{mth}-{d}(?!\d)", rf"(?<!\d)0?{day}[./-]0?{int(mth)}[./-]{y}(?!\d)"]
    return any(re.search(f, t) for f in forms)


def text_tokens(value) -> list[str]:
    return [t for t in re.split(r"[\s;,()/]+", norm_text(value)) if len(t) >= 2]


def value_in_text(value, unit: str, text: str) -> bool:
    """Does `value` visibly appear in `text`? Numbers as whole tokens in any grouping; dates with
    day, month and year; text with every significant token. This is the 'value is in its excerpt' check."""
    if not norm_ws(text) or value is None:
        return False
    if unit == "date":
        iso = parse_date(value)
        return bool(iso) and date_in_text(iso, text)
    if unit != "text":
        d = to_decimal(value)
        if d is None:
            return False
        if d == 0 and re.search(r"(^|\s)[-–—](\s|$)", text):
            return True
        return number_in_text(d, text)
    toks = text_tokens(value)
    if not toks:
        return False
    ex = norm_ws(text)
    return all(norm_ws(t) in ex for t in toks)


def _list_items(s, loose: bool = False) -> set[str]:
    sep = r";|,|\band\b" if loose else r";"
    return {norm_ws(x) for x in re.split(sep, str(s), flags=re.I) if norm_ws(x)}


def values_equal(a, b, unit: str, as_list: bool | None = None) -> bool:
    """Numbers within 0.005; dates as the same ISO day; text as the same normalised string.
    List fields (items separated by ';', e.g. lead managers, promoters) compare as sets."""
    if a is None or b is None:
        return False
    if unit not in ("text", "date"):
        da, db = to_decimal(a), to_decimal(b)
        return da is not None and db is not None and abs(da - db) < Decimal("0.006")
    if unit == "date":
        da, db = parse_date(a), parse_date(b)
        return da is not None and da == db
    loose = bool(as_list)               # a field declared `list: true` may also be separated by commas or "and"
    if as_list is None:
        as_list = ";" in str(a) or ";" in str(b)
    if as_list:
        ia, ib = _list_items(a, loose), _list_items(b, loose)
        return bool(ia) and ia == ib
    na, nb = norm_ws(a).rstrip("."), norm_ws(b).rstrip(".")
    return bool(na) and na == nb


def jsonable(v):
    """Decimals are stored as strings so nothing is rounded on the way to the database."""
    if isinstance(v, Decimal):
        return format(v.normalize(), "f") if v == v.to_integral_value() else format(v, "f")
    return v
