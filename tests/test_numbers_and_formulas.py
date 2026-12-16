from decimal import Decimal

import pytest

from ipolens.calc.expr import Formula, FormulaError
from ipolens.core.numbers import fmt_indian, number_variants, parse_date, parse_number, value_in_text, values_equal


@pytest.mark.parametrize("raw,want", [("(177.37)", "-177.37"), ("-", "0"), ("2,76,101.10", "276101.10"), ("12,174,046", "12174046"),
                                      ("₹ 700", "700"), ("1,361.19", "1361.19"), ("(3.20)", "-3.20"), ("Nil", "0"), ("9.75%", "9.75")])
def test_parse_number(raw, want):
    assert parse_number(raw) == Decimal(want)


def test_parse_number_rejects_text():
    assert parse_number("[●]") is None and parse_number("NA") is None


def test_indian_grouping():
    assert fmt_indian(12174046, 0) == "1,21,74,046"
    assert fmt_indian(Decimal("4009.747"), 2) == "4,009.75"
    assert fmt_indian(-177.37) == "−177.37"


def test_number_variants_cover_both_groupings():
    v = number_variants(12174046)
    assert "12,174,046" in v and "1,21,74,046" in v and "12174046" in v


@pytest.mark.parametrize("s,iso", [("October 14, 2026", "2026-10-14"), ("14 October 2026", "2026-10-14"), ("2026-10-14", "2026-10-14"), ("Smarch 3, 2026", None)])
def test_parse_date(s, iso):
    assert parse_date(s) == iso


def test_value_in_text():
    assert value_in_text("-177.37", "INR mn", "Restated Profit for the year (177.37) 508.80")
    assert value_in_text("0", "INR mn", "Long Term Borrowings - - - 152.72")
    assert value_in_text("2026-10-15", "date", "Thursday, October 15, 2026")
    assert not value_in_text("999.99", "INR mn", "Revenue 360.08 3,626.48")


def test_values_equal_tolerance_and_text():
    assert values_equal("3626.48", 3626.48, "INR mn")
    assert not values_equal("3626.48", "3626.49", "INR mn")
    assert values_equal("Tonbo Imaging India Limited", "TONBO IMAGING INDIA LIMITED", "text")


# ------------------------------------------------------------------ formula language
def env(d):
    return lambda n: Decimal(str(d[n])) if n in d and d[n] is not None else None


def test_exact_decimal_arithmetic():
    assert Formula("offer_shares * price / 10000000").evaluate(env({"offer_shares": 12174046, "price": 700})) == Decimal("852.18322")


@pytest.mark.parametrize("bad", ["__import__('os')", "a.b", "open('x')", "[1,2]", "'text'", "lambda: 1", "a if b else c"])
def test_formula_rejects_code(bad):
    with pytest.raises(FormulaError):
        Formula(bad)


def test_division_by_zero_and_positive_guard():
    with pytest.raises(FormulaError) as e:
        Formula("a / b").evaluate(env({"a": 1, "b": 0}))
    assert e.value.code == "division_by_zero"
    with pytest.raises(FormulaError) as e:
        Formula("p / eps").evaluate(env({"p": 700, "eps": -3.2}), positive={"eps"})
    assert e.value.code == "not_meaningful"


def test_negative_denominator_is_reported():
    seen = []
    Formula("a / b").evaluate(env({"a": 1, "b": -2}), on_division=lambda src, v: seen.append((src, v)))
    assert seen == [("b", Decimal(-2))]


def test_missing_input():
    with pytest.raises(FormulaError) as e:
        Formula("a + b").evaluate(env({"a": 1}))
    assert e.value.code == "missing_input" and "b" in e.value.detail


def test_floor_ceil_countneg():
    assert Formula("floor(-2.5)").evaluate(env({})) == -3
    assert Formula("ceil(572821.0) - 1").evaluate(env({})) == 572820
    assert Formula("countneg(a, b, c, d)").evaluate(env({"a": -1, "b": 2, "c": -3, "d": None})) == 2


def _excel_to_python(xl: str) -> str:
    import re
    s = xl.lstrip("=").replace("^", "**")
    s = re.sub(r"\bINT\(", "floor(", s).replace("AVERAGE(", "mean(").replace("MIN(", "min(").replace("MAX(", "max(").replace("ABS(", "abs(")
    s = s.replace("<0)*1", "<0)")
    return s


@pytest.mark.parametrize("f", ["(a / b - 1) * 100", "a - (b - c)", "a / (b * c)", "-(a + b) * c", "((a / b) ** (1 / (c - 1)) - 1) * 100",
                               "ceil(a * c / 100) - 1", "floor(a * 10000000 / (b * c))", "mean(a, b, c)", "a - b - c", "a / b / c"])
def test_excel_transpile_parity(f):
    """The Excel formula must compute exactly what the engine computes (operators and precedence)."""
    import math
    vals = {"a": Decimal("3626.48"), "b": Decimal("4690.8"), "c": Decimal("3")}
    engine = Formula(f).evaluate(lambda n: vals[n])
    xl = Formula(f).to_excel(lambda n: n)
    py = _excel_to_python(xl)
    got = eval(py, {"floor": math.floor, "mean": lambda *x: sum(x) / len(x), "min": min, "max": max, "abs": abs}, {k: float(v) for k, v in vals.items()})
    assert abs(float(engine) - float(got)) <= 1e-9 * max(1, abs(float(engine))), (f, xl)
