"""A small, safe formula language: parsed with Python's `ast`, evaluated in exact Decimal arithmetic.

Why not eval(): configuration is data owned by the bank, but it must never be able to run code.
Only numbers, names, + - * / **, comparisons, and/or/not, and a fixed set of functions are allowed.
The same AST is transpiled to an Excel formula, so the IPO Working recomputes every metric live.
"""
from __future__ import annotations

import ast
import decimal
import math
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from typing import Callable

FUNCS = {"floor", "ceil", "min", "max", "abs", "countneg", "mean"}


class FormulaError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code          # syntax | missing_input | division_by_zero | not_meaningful | domain
        self.detail = detail


class Formula:
    def __init__(self, text: str):
        self.text = text.strip()
        try:
            self.tree = ast.parse(self.text, mode="eval")
        except SyntaxError as e:
            raise FormulaError("syntax", f"cannot parse formula '{text}': {e.msg}") from None
        self._check(self.tree)
        self.names = sorted({n.id for n in ast.walk(self.tree) if isinstance(n, ast.Name) and n.id not in FUNCS})

    def _check(self, node):
        allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load, ast.Call,
                   ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd, ast.Compare,
                   ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Eq, ast.NotEq, ast.BoolOp, ast.And, ast.Or, ast.Not)
        for n in ast.walk(node):
            if not isinstance(n, allowed):
                raise FormulaError("syntax", f"'{type(n).__name__}' is not allowed in formulas")
            if isinstance(n, ast.Constant) and not isinstance(n.value, (int, float)):
                raise FormulaError("syntax", "only numeric constants are allowed")
            if isinstance(n, ast.Call):
                if not isinstance(n.func, ast.Name) or n.func.id not in FUNCS or n.keywords:
                    raise FormulaError("syntax", "unknown function")

    # ------------------------------------------------------------------ evaluation
    def evaluate(self, env: Callable[[str], Decimal | None], positive: set[str] | None = None,
                 on_division: Callable[[str, Decimal], None] | None = None) -> Decimal | bool:
        positive = positive or set()

        def ev(n):
            if isinstance(n, ast.Expression):
                return ev(n.body)
            if isinstance(n, ast.Constant):
                return Decimal(str(n.value))
            if isinstance(n, ast.Name):
                v = env(n.id)
                if v is None:
                    raise FormulaError("missing_input", n.id)
                if n.id in positive and v <= 0:
                    raise FormulaError("not_meaningful", f"{n.id} is {'zero' if v == 0 else 'negative'} ({v}); ratio not meaningful")
                return v
            if isinstance(n, ast.UnaryOp):
                v = ev(n.operand)
                if isinstance(n.op, ast.Not):
                    return not v
                return -v if isinstance(n.op, ast.USub) else v
            if isinstance(n, ast.BinOp):
                a, b = ev(n.left), ev(n.right)
                if isinstance(n.op, ast.Add):
                    return a + b
                if isinstance(n.op, ast.Sub):
                    return a - b
                if isinstance(n.op, ast.Mult):
                    return a * b
                if isinstance(n.op, ast.Div):
                    den_src = ast.unparse(n.right)
                    if b == 0:
                        raise FormulaError("division_by_zero", f"division by zero: {den_src} = 0")
                    if on_division:
                        on_division(den_src, b)
                    return a / b
                if isinstance(n.op, ast.Pow):
                    if a < 0 and b != b.to_integral_value():
                        raise FormulaError("domain", "fractional power of a negative number")
                    if a == 0 and b < 0:
                        raise FormulaError("division_by_zero", "zero raised to a negative power")
                    return a ** b
            if isinstance(n, ast.Compare):
                left = ev(n.left)
                for op, rc in zip(n.ops, n.comparators):
                    right = ev(rc)
                    ok = {ast.Gt: left > right, ast.GtE: left >= right, ast.Lt: left < right,
                          ast.LtE: left <= right, ast.Eq: left == right, ast.NotEq: left != right}[type(op)]
                    if not ok:
                        return False
                    left = right
                return True
            if isinstance(n, ast.BoolOp):
                vals = [ev(v) for v in n.values]
                return all(vals) if isinstance(n.op, ast.And) else any(vals)
            if isinstance(n, ast.Call):
                fn = n.func.id
                if fn == "countneg":
                    vals = []
                    for a in n.args:
                        try:
                            vals.append(ev(a))
                        except FormulaError as e:
                            if e.code != "missing_input":
                                raise
                    if not vals:
                        raise FormulaError("missing_input", "countneg: no inputs available")
                    return Decimal(sum(1 for v in vals if v < 0))
                args = [ev(a) for a in n.args]
                if fn == "floor":
                    return args[0].to_integral_value(rounding=ROUND_FLOOR)
                if fn == "ceil":
                    return args[0].to_integral_value(rounding=ROUND_CEILING)
                if fn == "mean":
                    return sum(args) / Decimal(len(args))
                if fn == "min":
                    return min(args)
                if fn == "max":
                    return max(args)
                if fn == "abs":
                    return abs(args[0])
            raise FormulaError("syntax", f"unsupported node {type(n).__name__}")

        from ..core.numbers import DEC_CTX
        with decimal.localcontext(DEC_CTX):
            return ev(self.tree)

    # ------------------------------------------------------------------ Excel
    def to_excel(self, ref: Callable[[str], str]) -> str:
        """Transpile to an Excel formula. `ref(name)` returns a cell reference or a literal."""
        prec = {ast.Add: 1, ast.Sub: 1, ast.Mult: 2, ast.Div: 2, ast.Pow: 3}

        def tx(n, parent_prec=0, right=False):
            if isinstance(n, ast.Expression):
                return tx(n.body)
            if isinstance(n, ast.Constant):
                v = n.value
                return str(int(v)) if float(v).is_integer() else repr(v)
            if isinstance(n, ast.Name):
                return ref(n.id)
            if isinstance(n, ast.UnaryOp):
                if isinstance(n.op, ast.Not):
                    return f"NOT({tx(n.operand)})"
                return ("-" if isinstance(n.op, ast.USub) else "") + tx(n.operand, 4)
            if isinstance(n, ast.BinOp):
                p = prec[type(n.op)]
                op = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Pow: "^"}[type(n.op)]
                s = f"{tx(n.left, p)}{op}{tx(n.right, p, True)}"
                need = p < parent_prec or (right and p == parent_prec and type(n.op) in (ast.Sub, ast.Div, ast.Add, ast.Mult))
                return f"({s})" if need else s
            if isinstance(n, ast.Compare):
                ops = {ast.Gt: ">", ast.GtE: ">=", ast.Lt: "<", ast.LtE: "<=", ast.Eq: "=", ast.NotEq: "<>"}
                parts = [tx(n.left)]
                for op, c in zip(n.ops, n.comparators):
                    parts.append(ops[type(op)] + tx(c))
                return "".join(parts)
            if isinstance(n, ast.BoolOp):
                return ("AND(" if isinstance(n.op, ast.And) else "OR(") + ",".join(tx(v) for v in n.values) + ")"
            if isinstance(n, ast.Call):
                fn = n.func.id
                args = [tx(a) for a in n.args]
                if fn == "floor":
                    return f"INT({args[0]})"
                if fn == "ceil":
                    return f"-INT(-({args[0]}))"
                if fn == "countneg":
                    return "(" + "+".join(f"({a}<0)*1" for a in args) + ")" if args else "0"
                return f"{'AVERAGE' if fn == 'mean' else fn.upper()}({','.join(args)})"
            raise FormulaError("syntax", "cannot transpile")

        return "=" + tx(self.tree)


def safe_float(d) -> float | None:
    if d is None or isinstance(d, bool):
        return None
    f = float(d)
    return f if math.isfinite(f) else None
