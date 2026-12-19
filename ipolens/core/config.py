"""Loads the YAML registries and expands period templates for one case.

Nothing IPO-specific lives in Python: a new IPO is a new case.yaml (+ documents and snapshots);
a policy change is a new policy YAML version. This module turns those files into one immutable
`Registry` that the engines use. The registry hash goes into every run, so an output can always
be tied to the exact configuration that produced it.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(os.environ.get("IPOLENS_ROOT", Path(__file__).resolve().parents[2]))
CONFIG_DIR = Path(os.environ.get("IPOLENS_CONFIG_DIR", ROOT / "config"))
CASES_DIR = Path(os.environ.get("IPOLENS_CASES_DIR", ROOT / "data" / "cases"))


def load_yaml(p: Path) -> Any:
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass(frozen=True)
class Period:
    id: str
    type: str          # annual | stub
    months: int
    end: str
    column: int
    header: tuple[str, ...] = ()


@dataclass
class PeriodContext:
    periods: list[Period]

    @property
    def annual(self) -> list[Period]:
        return sorted([p for p in self.periods if p.type == "annual"], key=lambda p: p.end, reverse=True)

    @property
    def stubs(self) -> list[Period]:
        return sorted([p for p in self.periods if p.type != "annual"], key=lambda p: p.end, reverse=True)

    def by_id(self, pid: str) -> Period | None:
        return next((p for p in self.periods if p.id == pid), None)

    def aliases(self) -> dict[str, str | None]:
        a = self.annual
        return {"LA": a[0].id if a else None, "FA": a[-1].id if a else None,
                "LS": self.stubs[0].id if self.stubs else None}

    def iterate(self, mode: str | None) -> list[dict[str, str]]:
        if not mode:
            return [{}]
        if mode == "all_periods":
            return [{"p": p.id} for p in sorted(self.periods, key=lambda p: p.column)]
        if mode == "annual":
            return [{"p": p.id} for p in self.annual]
        if mode == "annual_pairs":
            a = self.annual
            return [{"p": a[i].id, "p_prev": a[i + 1].id} for i in range(len(a) - 1)]
        raise ValueError(f"unknown for_each mode {mode}")


_TPL = re.compile(r"\{(p|p_prev|LA|FA|LS)\}")


class TemplateMissing(Exception):
    """A template refers to a period alias the case does not have (e.g. {LS} with no stub period)."""


def render(s: str, ctx: dict[str, str | None], pc: PeriodContext, field_keys: set[str] | None = None) -> str:
    def rep(m):
        v = ctx.get(m.group(1))
        if v is None:
            raise TemplateMissing(m.group(1))
        return v
    out = _TPL.sub(rep, s)
    # {all:ocf} -> ocf_Q1FY27, ocf_FY26, ...
    out = re.sub(r"\{all:([a-z_]+)\}",
                 lambda m: ", ".join(f"{m.group(1)}_{p.id}" for p in sorted(pc.periods, key=lambda p: p.column)), out)
    return out


def render_obj(o, ctx, pc):
    if isinstance(o, str):
        return render(o, ctx, pc)
    if isinstance(o, list):
        return [render_obj(x, ctx, pc) for x in o]
    if isinstance(o, dict):
        return {render(k, ctx, pc) if isinstance(k, str) else k: render_obj(v, ctx, pc) for k, v in o.items()}
    return o


@dataclass
class Registry:
    case: dict
    case_dir: Path
    periods: PeriodContext
    fields: dict[str, dict]
    groups: dict[str, dict]
    tables: dict[str, dict]
    outlines: dict[str, dict]
    peer_tables: dict[str, dict]
    constants: dict[str, Any]
    metrics: list[dict]
    metrics_na: list[dict]
    tie_outs: list[dict]
    cross_source: list[dict]
    signals: list[dict]
    policy: dict
    sources: dict
    security: dict
    icnote: dict
    snapshots: list[dict]
    versions: dict[str, str] = field(default_factory=dict)
    config_hash: str = ""

    @property
    def board(self) -> str:
        return self.case.get("board", "mainboard")

    def field_period(self, key: str) -> str:
        f = self.fields.get(key)
        return (f or {}).get("period") or "-"


def _expand_fields(raw: list[dict], pc: PeriodContext) -> dict[str, dict]:
    out: dict[str, dict] = {}
    aliases = pc.aliases()
    for f in raw:
        if f.get("per_period"):
            plist = pc.annual if f.get("periods") == "annual" else sorted(pc.periods, key=lambda p: p.column)
            for p in plist:
                g = copy.deepcopy(f)
                g["key"] = f["key"].replace("{p}", p.id)
                g["label"] = f["label"].replace("{p}", p.id)
                g["period"] = p.id
                g["column"] = p.column
                out[g["key"]] = g
        else:
            g = copy.deepcopy(f)
            try:
                g["key"] = render(f["key"], aliases, pc)
            except TemplateMissing:
                continue
            g.setdefault("period", "-")
            out[g["key"]] = g
    return out


def _expand(items: list[dict], pc: PeriodContext, consts: dict) -> tuple[list[dict], list[dict]]:
    """Expand for_each templates; items whose alias is missing are returned as not applicable."""
    ok, na = [], []
    aliases = pc.aliases()
    for it in items:
        for ctx in pc.iterate(it.get("for_each")):
            full = {**aliases, **ctx}
            body = {k: v for k, v in it.items() if k != "for_each"}
            try:
                ok.append(render_obj(body, full, pc))
            except TemplateMissing as e:
                na.append({"id": it["id"], "label": it.get("label", it["id"]), "reason": f"case has no {e} period"})
    return ok, na


def _outlines(base: dict, case_over: dict | None) -> dict:
    """Outline specs from fields.yaml, with per-case overrides from case.yaml `outlines:` (section headings
    such as the industry chapter's market section differ from one RHP to the next)."""
    out = copy.deepcopy(base or {})
    for k, v in (case_over or {}).items():
        out[k] = {**out.get(k, {}), **(v or {})}
    return out


def file_hash(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def load_registry(case_id_or_dir: str | Path, policy_override: str | None = None) -> Registry:
    case_dir = Path(case_id_or_dir)
    if not case_dir.is_absolute() or not case_dir.exists():
        case_dir = CASES_DIR / str(case_id_or_dir)
    case = load_yaml(case_dir / "case.yaml")
    pc = PeriodContext([Period(id=p["id"], type=p["type"], months=int(p["months"]), end=str(p["end"]),
                               column=int(p["column"]), header=tuple(p.get("header", [])))
                        for p in case.get("periods", [])])
    fields_cfg = load_yaml(CONFIG_DIR / "fields.yaml")
    metrics_cfg = load_yaml(CONFIG_DIR / "metrics.yaml")
    checks_cfg = load_yaml(CONFIG_DIR / "checks.yaml")
    policy_id = policy_override or case["policy"]
    policy_path = CONFIG_DIR / "policy" / f"{policy_id}.yaml"
    policy = load_yaml(policy_path)
    sources = load_yaml(CONFIG_DIR / "sources.yaml")
    security = load_yaml(CONFIG_DIR / "security.yaml")
    icnote = load_yaml(CONFIG_DIR / "ic_note.yaml")
    snaps = load_yaml(case_dir / case["snapshots"])["snapshots"] if case.get("snapshots") else []

    consts = dict(metrics_cfg.get("constants", {}))
    consts["N_ANNUAL"] = len(pc.annual)
    consts["N_PERIODS"] = len(pc.periods)
    metrics, metrics_na = _expand(metrics_cfg["metrics"], pc, consts)
    tie_outs, _ = _expand(checks_cfg.get("tie_outs", []), pc, consts)
    signals, _ = _expand(checks_cfg.get("signals", []), pc, consts)
    cross, _ = _expand(checks_cfg.get("cross_source", []), pc, consts)

    paths = [CONFIG_DIR / n for n in ("fields.yaml", "metrics.yaml", "checks.yaml", "sources.yaml", "ic_note.yaml")]
    paths += [policy_path, case_dir / "case.yaml"] + ([case_dir / case["snapshots"]] if case.get("snapshots") else [])
    reg = Registry(
        case=case, case_dir=case_dir, periods=pc,
        fields=_expand_fields(fields_cfg["fields"], pc), groups=fields_cfg.get("groups", {}),
        tables=fields_cfg.get("tables", {}), outlines=_outlines(fields_cfg.get("outlines", {}), case.get("outlines")),
        peer_tables=fields_cfg.get("peer_tables", {}),
        constants=consts, metrics=metrics, metrics_na=metrics_na, tie_outs=tie_outs,
        cross_source=cross, signals=signals, policy=policy, sources=sources, security=security,
        icnote=icnote, snapshots=snaps,
        versions={"fields": fields_cfg.get("version"), "metrics": metrics_cfg.get("version"),
                  "checks": checks_cfg.get("version"), "policy": f"{policy['policy_id']}-{policy['version']}",
                  "sources": sources.get("version"), "icnote": icnote.get("version")},
        config_hash=file_hash(paths),
    )
    return reg


def registry_summary(reg: Registry) -> dict:
    return {"case_id": reg.case["case_id"], "issuer": reg.case.get("issuer"), "board": reg.board,
            "versions": reg.versions, "config_sha256": reg.config_hash,
            "periods": [p.__dict__ for p in reg.periods.periods],
            "counts": {"fields": len(reg.fields), "metrics": len(reg.metrics), "tie_outs": len(reg.tie_outs),
                       "policy_rules": len(reg.policy.get("rules", [])), "limits": len(reg.policy.get("limits", []))}}


def dumps(o) -> str:
    return json.dumps(o, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
