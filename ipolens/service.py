"""Application service: the only place that changes state. The API is a thin layer over it.

Governance enforced here, not in the UI:
  * every decision needs a permission, an open exception, an allowed action and a reason
  * each exception names the permission needed to act on it (`requires`): judgement calls (policy
    outcomes, policy-version acknowledgement) need `judgement.record`, breaches `breach.acknowledge`
  * segregation of duties: whoever ran the extraction or resolved a data exception in a cycle cannot
    approve its note sections; whoever prepared or reviewed it cannot give final approval
  * final approval is bound to the amount the policy was tested at, and to a deviation reference
    when the case carries breaches
  * an approval is bound to the exact content it approved (fingerprint)
  * every state change writes a hash-chained audit event
"""
from __future__ import annotations

import datetime as dt
import hashlib
import inspect
import logging
import os
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse

import yaml
from sqlalchemy import select

from .core.config import CASES_DIR, CONFIG_DIR, ROOT, dumps, load_registry, load_yaml
from .core.numbers import parse_date, parse_number
from .extract.llm.adapters import adapter_from_env
from .ingest.pdf import IngestError, ingest_pdf, validate_pdf_bytes
from .ingest.periods import detect_periods
from .pipeline import MODES, compute, extract
from .review.exceptions import is_judgement
from .security.auth import ENV, SEC, User
from .security.masking import MASK, MASKED_AUDIT_ACTIONS, mask_snapshot
from .store import db as S
from .validate.evidence import parse_ts

log = logging.getLogger("ipolens")
UPLOAD_CASES = Path(os.environ.get("IPOLENS_UPLOAD_CASES", ROOT / "var" / "cases"))
MIN_REASON = 10
AMOUNT_TOLERANCE = Decimal("0.005")


class Forbidden(Exception):
    pass


class Invalid(Exception):
    pass


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "case"


class Service:
    def __init__(self, store: S.Store | None = None):
        self.store = store or S.Store()
        self._regs, self._docs = {}, {}
        self._lock = threading.RLock()
        self._case_locks: dict[str, threading.Lock] = {}
        self.pool = ThreadPoolExecutor(max_workers=int(os.environ.get("IPOLENS_WORKERS", "2")))
        self.bootstrap()

    # ------------------------------------------------------------------ registry / documents
    def bootstrap(self):
        if hasattr(self.store, "reap_stale_jobs"):     # jobs a previous process left running can never finish
            try:
                n = self.store.reap_stale_jobs()
                if n:
                    log.warning("marked %s interrupted job(s) as failed at startup", n)
            except Exception:
                log.exception("could not reap stale jobs at startup")
        for d in sorted(CASES_DIR.glob("*/case.yaml")):
            cfg = load_yaml(d)
            if not self.store.one(S.cases, case_id=cfg["case_id"]):
                self.store.insert(S.cases, case_id=cfg["case_id"], issuer=cfg.get("issuer"), board=cfg.get("board"),
                                  config_dir=str(d.parent), created_by="system", created_at=_now(), meta={"origin": "configured case"})
                self.store.audit(cfg["case_id"], "system", "system", "case_registered", cfg["case_id"], after={"config_dir": d.parent.name})
        mode = os.environ.get("IPOLENS_AUTORUN")
        if mode:                                         # public demo: a fresh instance shows a first draft at once
            for c in self.store.rows(S.cases):
                if not self.store.one(S.versions, case_id=c["case_id"]):
                    jid = uuid.uuid4().hex[:12]
                    self.store.insert(S.jobs, id=jid, case_id=c["case_id"], kind=f"extract:{mode}", status="queued", progress=0,
                                      message="autorun", created_at=_now(), created_by="system")
                    self._run_extraction(jid, c["case_id"], mode, None, User("system", "System (autorun)", "analyst"))

    def _case(self, case_id: str) -> dict:
        c = self.store.one(S.cases, case_id=case_id)
        if not c:
            raise Invalid(f"unknown case {case_id}")
        return c

    def registry(self, case_id: str):
        with self._lock:
            if case_id not in self._regs:
                self._regs[case_id] = load_registry(Path(self._case(case_id)["config_dir"]))
            return self._regs[case_id]

    def doc(self, case_id: str):
        with self._lock:
            if case_id not in self._docs:
                reg = self.registry(case_id)
                d = next(x for x in reg.case["documents"] if x["id"] == "rhp")
                idx = ingest_pdf(reg.case_dir / d["file"], doc_id="rhp", doc_type=d.get("type", "RHP"), tier=d.get("tier", 1),
                                 version_date=d.get("version_date"), source_owner=d.get("source_owner"),
                                 confidentiality=d.get("confidentiality", "public"))
                if not self.store.one(S.documents, case_id=case_id, sha256=idx.record.sha256):
                    _, p = self.store.put_object((reg.case_dir / d["file"]).read_bytes())
                    self.store.insert(S.documents, case_id=case_id, doc_id="rhp", file_name=idx.record.file_name, doc_type=idx.record.doc_type,
                                      tier=idx.record.tier, sha256=idx.record.sha256, size_bytes=idx.record.size_bytes, pages=idx.record.page_count,
                                      version_date=idx.record.version_date, source_owner=idx.record.source_owner,
                                      confidentiality=idx.record.confidentiality, storage_path=str(p), ingested_at=idx.record.ingested_at,
                                      ingested_by="system", meta={"page_offset": idx.record.page_offset, "ocr_engine": idx.record.ocr_engine,
                                                                  "needs_ocr_unavailable": idx.record.needs_ocr_unavailable})
                    self.store.audit(case_id, "system", "system", "document_registered", idx.record.file_name,
                                     after={"sha256": idx.record.sha256, "pages": idx.record.page_count, "type": idx.record.doc_type,
                                            "confidentiality": idx.record.confidentiality, "version_date": idx.record.version_date})
                self._docs[case_id] = idx
            return self._docs[case_id]

    # ------------------------------------------------------------------ store adapters
    # The Store provides efficient queries (latest row by ORDER BY ... DESC LIMIT 1, version metadata
    # without the snapshot blob) and a cross-process case lock. The fallbacks keep an older Store working.
    def case_lock(self, case_id):
        """Serialises every state change on one case (read, check, insert decision, recompute). Not re-entrant:
        public operations take it once and call the *_locked helpers."""
        if hasattr(self.store, "case_lock"):
            return self.store.case_lock(case_id)
        with self._lock:
            return self._case_locks.setdefault(case_id, threading.Lock())

    def _latest_row(self, table, order_col, **where) -> dict | None:
        if hasattr(self.store, "latest"):
            return self.store.latest(table, order_col, **where)
        return self.store.one(table, order=order_col, **where)

    def _version_meta(self, case_id: str) -> list[dict]:
        if hasattr(self.store, "version_meta"):
            rows = self.store.version_meta(case_id)
        else:
            rows = self.store.rows(S.versions, order=S.versions.c.version, case_id=case_id)
        out = []
        for r in rows:
            r = dict(r)
            snap = r.pop("snapshot", None) or {}
            r.setdefault("summary", snap.get("summary"))
            r.setdefault("gate", snap.get("gate"))
            if snap.get("mode") is not None:
                r.setdefault("mode", snap.get("mode"))
            out.append(r)
        return sorted(out, key=lambda r: r["version"])

    # ------------------------------------------------------------------ cases
    def list_cases(self, user: User) -> list[dict]:
        out = []
        for c in self.store.rows(S.cases, order=S.cases.c.created_at):
            vs = self._version_meta(c["case_id"])
            v = vs[-1] if vs else {}
            out.append({"case_id": c["case_id"], "issuer": c["issuer"], "board": c["board"], "created_by": c["created_by"],
                        "created_at": c["created_at"], "version": v.get("version"), "summary": v.get("summary"),
                        "mode": v.get("mode"), "updated_at": v.get("created_at")})
        return out

    def create_from_upload(self, user: User, data: bytes, filename: str, issuer: str | None, board: str, exchanges: list[str]) -> dict:
        if not user.can("case.create"):
            raise Forbidden("your role cannot create cases")
        if board not in ("mainboard", "sme"):
            raise Invalid("board must be mainboard or sme")
        try:
            validate_pdf_bytes(data)
        except IngestError as e:
            raise Invalid(str(e))
        h = hashlib.sha256(data).hexdigest()
        tmp = UPLOAD_CASES / f"_ingest_{h[:12]}"
        tmp.mkdir(parents=True, exist_ok=True)
        (tmp / "rhp.pdf").write_bytes(data)
        try:
            idx = ingest_pdf(tmp / "rhp.pdf", doc_id="rhp")
        except IngestError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            raise Invalid(str(e))
        periods = detect_periods(idx)
        if not periods:
            shutil.rmtree(tmp, ignore_errors=True)
            raise Invalid("could not find the restated financial summary or its period header; configure the case periods manually")
        name = issuer or _guess_issuer(idx) or Path(filename).stem
        case_id = f"{slug(name)}-{h[:6]}"
        if self.store.one(S.cases, case_id=case_id):
            shutil.rmtree(tmp, ignore_errors=True)
            return {"case_id": case_id, "existing": True}
        cdir = UPLOAD_CASES / case_id
        if cdir.exists():
            shutil.rmtree(cdir)
        tmp.rename(cdir)
        policy = load_yaml(CASES_DIR / "tonbo" / "case.yaml")["policy"] if (CASES_DIR / "tonbo" / "case.yaml").exists() else "AU-IP-DEMO-2026.1"
        case = {"case_id": case_id, "issuer": name, "board": board, "exchanges": exchanges or ["NSE", "BSE"], "policy": policy,
                "documents": [{"id": "rhp", "file": "rhp.pdf", "type": "RHP", "tier": 1, "version_date": None,
                               "source_owner": f"uploaded by {user.username}", "confidentiality": "public"}],
                "periods": periods, "snapshots": None, "gold": "gold.json",
                "bank_inputs": {k: None for k in (load_yaml(CONFIG_DIR / "sources.yaml").get("input_catalogue") or {})}}
        (cdir / "case.yaml").write_text("# generated at upload; periods detected from the restated P&L header\n" +
                                        yaml.safe_dump(case, sort_keys=False, allow_unicode=True), encoding="utf-8")
        self.store.insert(S.cases, case_id=case_id, issuer=name, board=board, config_dir=str(cdir), created_by=user.username,
                          created_at=_now(), meta={"origin": "upload", "file_name": filename, "periods_detected": periods})
        self.store.audit(case_id, user.username, user.role, "case_created", case_id,
                         after={"file": filename, "sha256": h, "periods_detected": [p["id"] for p in periods], "board": board})
        self.doc(case_id)
        return {"case_id": case_id, "periods": periods, "issuer": name}

    # ------------------------------------------------------------------ extraction jobs
    def start_extraction(self, user: User, case_id: str, mode: str, provider: str | None = None) -> str:
        if not user.can("case.run"):
            raise Forbidden("your role cannot run extraction")
        if mode not in MODES:
            raise Invalid(f"mode must be one of {MODES}")
        reg = self.registry(case_id)
        if mode == "gold" and not (reg.case_dir / reg.case.get("gold", "gold.json")).exists():
            raise Invalid("this case has no hand-labelled gold set")
        adapter = None
        if mode in ("pattern+llm", "llm"):
            try:
                adapter = adapter_from_env(provider)
            except Exception as e:
                raise Invalid(f"LLM not available: {e}")
            if adapter is None:
                raise Invalid("no LLM configured (set IPOLENS_LLM_PROVIDER); use the pattern reader")
        job_id = uuid.uuid4().hex[:12]
        self.store.insert(S.jobs, id=job_id, case_id=case_id, kind=f"extract:{mode}", status="queued", progress=0,
                          message="queued", created_at=_now(), created_by=user.username)
        self.store.audit(case_id, user.username, user.role, "extraction_started", mode, after={"job": job_id, "model": getattr(adapter, "name", None)})
        if os.environ.get("IPOLENS_SYNC_JOBS") == "1":       # serverless: no background threads
            self._run_extraction(job_id, case_id, mode, adapter, user)
        else:
            self.pool.submit(self._run_extraction, job_id, case_id, mode, adapter, user)
        return job_id

    def _run_extraction(self, job_id, case_id, mode, adapter, user: User):
        try:
            self.store.update_job(job_id, status="running", progress=5, message="reading document")
            doc = self.doc(case_id)
            reg = self.registry(case_id)
            prog = lambda msg, i, n: self.store.update_job(job_id, progress=10 + int(80 * i / max(1, n)), message=msg)
            art = extract(reg, doc, mode, adapter=adapter, progress=prog)
            art_sha = hashlib.sha256(dumps(art).encode()).hexdigest()
            ex_id = self.store.insert(S.extractions, case_id=case_id, mode=mode, model=art.get("model"), created_at=_now(),
                                      created_by=user.username, artifact=art, artifact_sha256=art_sha)
            self.store.audit(case_id, user.username, user.role, "extraction_completed", f"extraction {ex_id}",
                             after={"mode": mode, "fields": len(art["merged"]), "sha256": art_sha, "llm_calls": len(art.get("llm_calls", []))})
            self._recompute(case_id, user, f"extraction {ex_id} ({mode})")
            self.store.update_job(job_id, status="done", progress=100, message="complete", finished_at=_now())
        except Exception as e:  # surfaced to the user; the case state is unchanged
            log.exception("extraction job %s failed (case %s, mode %s)", job_id, case_id, mode)
            self.store.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}"[:500], finished_at=_now())
            self.store.audit(case_id, "system", "system", "extraction_failed", job_id, after=str(e)[:300])

    def job(self, job_id: str) -> dict | None:
        return self.store.one(S.jobs, id=job_id)

    # ------------------------------------------------------------------ versions
    def _current_extraction(self, case_id) -> dict | None:
        return self._latest_row(S.extractions, S.extractions.c.id, case_id=case_id)

    def _latest_version_row(self, case_id) -> dict | None:
        return self._latest_row(S.versions, S.versions.c.version, case_id=case_id)

    def _decisions(self, case_id, extraction_id) -> list[dict]:
        rows = self.store.rows(S.decisions, order=S.decisions.c.id, case_id=case_id, extraction_id=extraction_id)
        out = []
        for r in rows:
            d = dict(r["payload"] or {})
            d.update(kind=r["kind"], exception_id=r["exception_id"], action=r["action"], reason=r["reason"], actor=r["actor"], role=r["role"], at=r["at"], decision_id=r["id"])
            out.append(d)
        return out

    def _recompute(self, case_id: str, user: User, trigger: str) -> dict:
        with self.case_lock(case_id):
            return self._recompute_locked(case_id, user, trigger)

    def _recompute_locked(self, case_id: str, user: User, trigger: str) -> dict:
        ex = self._current_extraction(case_id)
        if not ex:
            raise Invalid("run an extraction first")
        last = self._latest_version_row(case_id)
        ver = (last["version"] if last else 0) + 1
        decs = self._decisions(case_id, ex["id"])
        reg = self.registry(case_id)
        adapter = None
        if ex["mode"] in ("pattern+llm", "llm") and os.environ.get("IPOLENS_LLM_NARRATIVE", "1") == "1":
            try:
                adapter = adapter_from_env()
            except Exception:
                adapter = None
        snap = compute(reg, self.doc(case_id), ex["artifact"], decs, version=ver, adapter=adapter)
        snap["extraction_id"] = ex["id"]
        self.store.insert(S.versions, case_id=case_id, version=ver, extraction_id=ex["id"], decision_count=len(decs), snapshot=snap,
                          snapshot_sha256=snap["snapshot_sha256"], created_at=_now(), created_by=user.username, trigger=trigger)
        self.store.audit(case_id, "system", "system", "version_generated", f"v{ver}", before=f"v{ver - 1}" if last else "",
                         after={"sha256": snap["snapshot_sha256"], "open_exceptions": snap["summary"]["exceptions_open"],
                                "conclusion": snap["gate"]["state"]}, reason=trigger, version=ver)
        return snap

    def _latest_raw(self, case_id: str) -> dict | None:
        v = self._latest_version_row(case_id)
        return v["snapshot"] if v else None

    def latest(self, case_id: str, user: User) -> dict | None:
        if not user.can("case.read"):
            raise Forbidden("no read access")
        s = self._latest_raw(case_id)
        return self.mask(s, user) if s else None

    def version(self, case_id: str, version: int, user: User) -> dict | None:
        if not user.can("case.read"):
            raise Forbidden("no read access")
        v = self.store.one(S.versions, case_id=case_id, version=version)
        return self.mask(v["snapshot"], user) if v else None

    def versions(self, case_id: str) -> list[dict]:
        return [{"version": r["version"], "created_at": r.get("created_at"), "created_by": r.get("created_by"), "trigger": r.get("trigger"),
                 "sha256": r.get("snapshot_sha256"), "decisions": r.get("decision_count"), "extraction_id": r.get("extraction_id"),
                 "open_exceptions": (r.get("summary") or {}).get("exceptions_open"),
                 "conclusion": (r.get("gate") or {}).get("state")}
                for r in self._version_meta(case_id)]

    def diff(self, case_id: str, a: int, b: int) -> dict:
        va, vb = self.store.one(S.versions, case_id=case_id, version=a), self.store.one(S.versions, case_id=case_id, version=b)
        if not va or not vb:
            raise Invalid("version not found")
        A, B = va["snapshot"], vb["snapshot"]
        out = {"from": a, "to": b, "fields": [], "metrics": [], "policy": [], "exceptions": [], "sections": []}
        for k in sorted(set(A["fields"]) | set(B["fields"])):
            fa, fb = A["fields"].get(k, {}), B["fields"].get(k, {})
            if (fa.get("value"), fa.get("status")) != (fb.get("value"), fb.get("status")):
                out["fields"].append({"key": k, "from": [fa.get("value"), fa.get("status")], "to": [fb.get("value"), fb.get("status")]})
        for k in sorted(set(A["metrics"]) | set(B["metrics"])):
            ma, mb = A["metrics"].get(k, {}), B["metrics"].get(k, {})
            if (ma.get("value"), ma.get("status")) != (mb.get("value"), mb.get("status")):
                out["metrics"].append({"id": k, "from": [ma.get("value_display"), ma.get("status")], "to": [mb.get("value_display"), mb.get("status")]})
        pa = {r["id"]: r["status"] for r in A["policy"]["rules"]}
        for r in B["policy"]["rules"]:
            if pa.get(r["id"]) != r["status"]:
                out["policy"].append({"id": r["id"], "from": pa.get(r["id"]), "to": r["status"]})
        xa = {x["id"]: x["state"] for x in A["exceptions"]}
        for x in B["exceptions"]:
            if xa.get(x["id"]) != x["state"]:
                out["exceptions"].append({"id": x["id"], "from": xa.get(x["id"]), "to": x["state"]})
        sa = {s["id"]: s["fingerprint"] for s in A["note"]["sections"]}
        out["sections"] = [s["id"] for s in B["note"]["sections"] if sa.get(s["id"]) != s["fingerprint"]]
        return out

    # ------------------------------------------------------------------ audit with structured meta (C6)
    def _audit(self, case_id, actor, role, action, target="", before="", after="", reason="", version=None, meta=None):
        if meta is not None and self._audit_takes_meta():
            return self.store.audit(case_id, actor, role, action, target, before=before, after=after, reason=reason, version=version, meta=meta)
        return self.store.audit(case_id, actor, role, action, target, before=before, after=after, reason=reason, version=version)

    def _audit_takes_meta(self) -> bool:
        if not hasattr(self, "_meta_ok"):
            try:
                self._meta_ok = "meta" in inspect.signature(self.store.audit).parameters
            except (TypeError, ValueError):
                self._meta_ok = False
        return self._meta_ok

    def audit_events(self, case_id: str, user: User) -> list[dict]:
        """Audit events for one case, with bank-internal amounts masked for users below `confidential`."""
        if not (user.can("audit.read") or user.can("case.read")):
            raise Forbidden("no audit access")
        evs = self.store.audit_events(case_id)
        if user.cleared_for("confidential"):
            return evs
        out = []
        for ev in evs:
            ev = dict(ev)
            if ev.get("action") in MASKED_AUDIT_ACTIONS:
                for k in ("before", "after", "meta"):
                    if ev.get(k) not in (None, ""):
                        ev[k] = MASK
                ev["masked"] = True
            out.append(ev)
        return out

    def _doc_name(self, snap: dict) -> str | None:
        return (snap.get("document") or {}).get("file_name")

    def _decision_meta(self, snap: dict, x: dict, action: str, payload: dict) -> dict:
        """What changed, where it came from and what it was before: source file, page, original and revised value."""
        meta = {"field": None, "source_file": None, "pdf_page": None, "rhp_page": None, "original_value": None,
                "revised_value": None, "exception_type": x.get("type")}
        fld = payload.get("field") or x.get("field")
        if fld and fld in snap["fields"]:
            f = snap["fields"][fld]
            meta.update(field=fld, source_file=self._doc_name(snap), pdf_page=f.get("pdf_page"), rhp_page=f.get("rhp_page"),
                        original_value=f.get("value"))
            if action in ("correct", "choose"):
                meta["revised_value"] = payload.get("value")
                if payload.get("pdf_page"):
                    meta["pdf_page"] = payload["pdf_page"]
            elif action == "accept":
                meta["revised_value"] = f.get("value")
        if action == "choose" and x["type"] == "source_conflict":
            cands = x.get("candidates") or []
            chosen = cands[payload.get("candidate", 0)] if cands else {}
            meta["field"] = meta["field"] or payload.get("metric") or x["id"].removeprefix("CNF-").lower()
            meta["original_value"] = "; ".join(f"{c.get('label')}: {c.get('value')}" for c in cands)
            meta["revised_value"] = payload.get("value")
            src_fields = [k for k in (chosen.get("fields") or []) if k in snap["fields"]]
            if src_fields:
                f = snap["fields"][src_fields[0]]
                meta.update(source_file=self._doc_name(snap), pdf_page=f.get("pdf_page"), rhp_page=f.get("rhp_page"))
            else:
                meta["source_file"] = chosen.get("source") or chosen.get("label")
        elif action == "supply_input":
            keys = sorted((payload.get("value") or {}).keys())
            inputs = snap.get("inputs") or {}
            meta.update(field=", ".join(keys), source_file="bank input (CME summary / proposal)",
                        original_value={k: (inputs.get(k) or {}).get("value") for k in keys}, revised_value=payload.get("value"))
        elif action == "update_snapshot":
            key = payload.get("snapshot")
            old = next((sn for sn in snap.get("snapshots", []) if sn.get("key") == key), {})
            v = payload.get("value") or {}
            meta.update(field=key, source_file=v.get("url") or v.get("source"), original_value=old.get("value"),
                        revised_value=v.get("value"))
        elif action == "set_outcome":
            rule = next((r for r in snap["policy"]["rules"] if "POL-" + r["id"] == x["id"]), {})
            meta.update(field=rule.get("id"), source_file=f"policy {snap['policy'].get('version')}",
                        original_value=rule.get("status"), revised_value=payload.get("value"))
        elif action in ("acknowledge", "not_applicable") and meta["revised_value"] is None:
            if meta["original_value"] is None:
                meta["original_value"] = x.get("state")
            meta["revised_value"] = "acknowledged" if action == "acknowledge" else "not applicable"
        return meta

    # ------------------------------------------------------------------ decisions
    @staticmethod
    def _check_reason(reason) -> str:
        reason = (reason or "").strip()
        if len(reason) < MIN_REASON:
            raise Invalid(f"a reason of at least {MIN_REASON} characters is required; it goes to the audit trail")
        return reason

    def decide(self, user: User, case_id: str, body: dict) -> dict:
        reason = self._check_reason(body.get("reason"))
        if not user.can("case.read"):
            raise Forbidden("no read access")
        with self.case_lock(case_id):
            return self._decide_locked(user, case_id, body, reason)

    def _decide_locked(self, user: User, case_id: str, body: dict, reason: str) -> dict:
        snap = self._latest_raw(case_id)
        if not snap:
            raise Invalid("no version to review yet")
        xid, action = body.get("exception_id"), body.get("action")
        x = next((e for e in snap["exceptions"] if e["id"] == xid), None)
        if not x:
            raise Invalid(f"exception {xid} not found in the current version")
        if x["state"] != "open":
            raise Invalid(f"{xid} is already resolved")
        if action not in x["actions"]:
            raise Invalid(f"action '{action}' is not allowed for {x['type']} (allowed: {', '.join(x['actions'])})")
        need = x.get("requires") or "exception.resolve"
        if not user.can(need):
            if need == "judgement.record":
                raise Forbidden(f"{x['type'].replace('_', ' ')} needs a reviewer's judgement")
            if need == "breach.acknowledge":
                raise Forbidden("a breach must be acknowledged by a reviewer or the approver")
            raise Forbidden("your role cannot resolve exceptions")
        if x["type"] == "policy_version" and ENV == "production":
            raise Invalid("approve the policy version in config first: a draft or unmapped policy cannot be acknowledged in production")
        payload = {"exception": {k: x.get(k) for k in ("type", "severity", "title", "detail")}}
        value = body.get("value")
        unit = x.get("unit")
        if action in ("correct", "accept", "not_applicable"):
            fld = body.get("field") or x.get("field")
            if x["type"] == "tie_out":
                if fld not in (x.get("fields") or []):
                    raise Invalid("choose one of the fields in this tie-out to correct")
                unit = snap["fields"][fld]["unit"]
            if not fld or fld not in snap["fields"]:
                raise Invalid("this exception has no field to correct")
            unit = unit or snap["fields"][fld]["unit"]
            payload["field"] = fld
            if action == "correct":
                payload["value"] = self._typed(value, unit)
                if body.get("pdf_page"):
                    try:
                        n = int(body["pdf_page"])
                    except (TypeError, ValueError):
                        raise Invalid("pdf_page must be a page number")
                    if not 1 <= n <= len(self.doc(case_id).pages):
                        raise Invalid("pdf_page out of range")
                    payload["pdf_page"] = n
        elif action == "choose":
            cands = x.get("candidates") or []
            try:
                i = int(body.get("candidate"))
                if i < 0:
                    raise IndexError(i)
                cand = cands[i]
            except (TypeError, ValueError, IndexError):
                raise Invalid("choose one of the listed candidates")
            payload.update(candidate=i, value=cand["value"], source=cand.get("label") or cand.get("reader"))
            if x["type"] == "reader_disagreement":
                payload["field"] = x["field"]
                if cand.get("pdf_page"):
                    payload["pdf_page"] = cand["pdf_page"]
            elif x["type"] == "source_conflict" and i > 0:
                cid = xid.removeprefix("CNF-")
                cs = next(c for c in self.registry(case_id).cross_source if c["id"] == cid)
                payload["metric"] = cs["primary"]["metric"]
        elif action == "set_outcome":
            if value not in (x.get("outcomes") or []):
                raise Invalid(f"outcome must be one of {x.get('outcomes')}")
            payload["value"] = value
        elif action == "supply_input":
            need_in = x.get("needs_input")
            need_in = [need_in] if isinstance(need_in, str) else (need_in or [])
            if not isinstance(value, dict) or not need_in or set(value) - set(need_in) or any(k not in value for k in need_in):
                raise Invalid(f"supply exactly these inputs: {need_in}")
            payload["value"] = {k: str(self._typed(v, "INR Cr")) for k, v in value.items()}
            if any(parse_number(v) < 0 for v in payload["value"].values()):
                raise Invalid("exposure and limit amounts cannot be negative")
        elif action == "update_snapshot":
            payload.update(self._snapshot_payload(case_id, x, body, value, unit))
        meta = self._decision_meta(snap, x, action, payload)
        self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="resolve", exception_id=xid, action=action,
                          payload=payload, reason=reason, actor=user.username, role=user.role, at=_now())
        before = meta["original_value"] if meta.get("original_value") is not None else x["state"]
        self._audit(case_id, user.username, user.role, f"exception_{action}", xid, before=before,
                    after=payload.get("value", action), reason=reason, version=snap["version"], meta=meta)
        return self._recompute_locked(case_id, user, f"{user.username} {action} {xid}")

    def _snapshot_payload(self, case_id: str, x: dict, body: dict, value, unit) -> dict:
        if not isinstance(value, dict) or value.get("value") in (None, ""):
            raise Invalid("give value, source, url and retrieved_at")
        key = x.get("snapshot")
        if x["type"] == "calc_blocked":       # a blocked calculation whose missing root input is a market input
            key = body.get("snapshot") or value.get("key") or key
            if key not in (x.get("snapshots") or []):
                raise Invalid(f"enter one of the missing market inputs: {', '.join(x.get('snapshots') or [])}")
            unit = (self.registry(case_id).sources.get("snapshot_catalogue") or {}).get(key, {}).get("unit", unit)
        ts, prec = parse_ts(value.get("retrieved_at"))
        if ts is None or prec != "time":
            raise Invalid("retrieved_at must be a full timestamp, e.g. 2026-10-12T09:30:00+05:30")
        if ts > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
            raise Invalid("retrieved_at is in the future")
        source = str(value.get("source") or "").strip()
        if not source:
            raise Invalid("the source is required")
        url = str(value.get("url") or "").strip()
        if url:
            u = urlparse(url)
            if u.scheme not in ("http", "https") or not u.netloc:
                raise Invalid("the URL must start with http:// or https://")
        try:
            tier = int(value.get("tier", 5))
        except (TypeError, ValueError):
            raise Invalid("tier must be a number from 1 to 6")
        if not 1 <= tier <= 6:
            raise Invalid("tier must be a number from 1 to 6")
        return {"snapshot": key, "value": {"value": str(self._typed(value["value"], unit or "INR")), "source": source[:300],
                                           "url": url or None, "retrieved_at": ts.isoformat(), "tier": tier}}

    @staticmethod
    def _typed(v, unit):
        if v is None or str(v).strip() == "":
            raise Invalid("a value is required")
        if unit == "date":
            d = parse_date(str(v))
            if not d:
                raise Invalid("date must look like 2026-10-15 or October 15, 2026")
            return d
        if unit == "text":
            return str(v).strip()[:500]
        n = parse_number(str(v))
        if n is None:
            raise Invalid(f"'{v}' is not a number")
        return str(n)

    # ------------------------------------------------------------------ reviewer challenge (Task 6)
    def challenge_field(self, user: User, case_id: str, field_key: str, reason: str) -> dict:
        """A reviewer doubts a value the system verified: the field gets an open, high-severity exception
        (CHL-<field>) that someone must correct or accept, with a reason. The extraction is never edited."""
        if not user.can("field.challenge"):
            raise Forbidden("your role cannot challenge values")
        reason = self._check_reason(reason)
        with self.case_lock(case_id):
            snap = self._latest_raw(case_id)
            if not snap:
                raise Invalid("no version to review yet")
            if field_key not in snap["fields"]:
                raise Invalid(f"unknown field {field_key}")
            xid = "CHL-" + field_key
            if any(x["id"] == xid and x["state"] == "open" for x in snap["exceptions"]):
                raise Invalid(f"{field_key} is already challenged")
            f = snap["fields"][field_key]
            payload = {"field": field_key, "exception": {"type": "reviewer_challenge", "severity": "high",
                                                         "title": f"Challenged: {f.get('label')}", "detail": reason}}
            self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="resolve", exception_id=xid,
                              action="challenge", payload=payload, reason=reason, actor=user.username, role=user.role, at=_now())
            meta = {"field": field_key, "source_file": self._doc_name(snap), "pdf_page": f.get("pdf_page"), "rhp_page": f.get("rhp_page"),
                    "original_value": f.get("value"), "revised_value": None, "exception_type": "reviewer_challenge"}
            self._audit(case_id, user.username, user.role, "field_challenged", xid, before=f.get("value"), after="challenged",
                        reason=reason, version=snap["version"], meta=meta)
            s = self._recompute_locked(case_id, user, f"{user.username} challenged {field_key}")
            return {"version": s["version"], "summary": s["summary"]}

    # ------------------------------------------------------------------ bank-internal inputs
    def input_catalogue(self, case_id: str) -> dict:
        return {k: v for k, v in (self.registry(case_id).sources.get("input_catalogue") or {}).items() if v.get("kind") == "input"}

    def update_input(self, user: User, case_id: str, key: str, value, reason: str) -> dict:
        """Sets or changes a bank-internal input (proposed bid, CME exposures and limits) with a reason, then
        recomputes: every check and limit that depends on it is re-tested, and section approvals whose
        content it changes re-open."""
        if not user.can("input.edit"):
            raise Forbidden("your role cannot change bank inputs")
        cat = self.input_catalogue(case_id)
        if key not in cat:
            raise Invalid(f"unknown bank input '{key}' (allowed: {', '.join(cat)})")
        reason = self._check_reason(reason)
        v = self._typed(value, "INR Cr")
        n = parse_number(v)
        if n < 0:
            raise Invalid("exposure and limit amounts cannot be negative")
        if cat[key].get("min") is not None and n < Decimal(str(cat[key]["min"])):
            raise Invalid(f"{cat[key]['label']} must be at least {cat[key]['min']}")
        with self.case_lock(case_id):
            snap = self._latest_raw(case_id)
            if not snap:
                raise Invalid("no version to review yet")
            old = ((snap.get("inputs") or {}).get(key) or {}).get("value")
            payload = {"value": {key: str(v)}, "input": key}
            self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="resolve", exception_id="INP-" + key,
                              action="supply_input", payload=payload, reason=reason, actor=user.username, role=user.role, at=_now())
            meta = {"field": key, "source_file": "bank input (CME summary / proposal)", "pdf_page": None, "rhp_page": None,
                    "original_value": None if old is None else str(old), "revised_value": str(v), "exception_type": None}
            self._audit(case_id, user.username, user.role, "input_updated", key, before="" if old is None else str(old), after=str(v),
                        reason=reason, version=snap["version"], meta=meta)
            s = self._recompute_locked(case_id, user, f"{user.username} set {key}")
            return {"version": s["version"], "summary": s["summary"]}

    # ------------------------------------------------------------------ approvals
    @staticmethod
    def _makers(decs: list[dict], ex: dict, *, judgement_counts: bool) -> set[str]:
        """People who prepared the cycle: ran the extraction, supplied inputs or resolved data exceptions.
        With judgement_counts, judgements, challenges and section approvals count too (for final approval).
        Acknowledging a breach is a check on the cycle, not preparation, so it never makes someone a maker."""
        makers = {ex["created_by"]}
        for d in decs:
            if d["kind"] == "resolve":
                t = (d.get("exception") or {}).get("type")
                if t == "policy_breach":
                    continue
                if d.get("action") == "challenge" or is_judgement(t):
                    if judgement_counts:
                        makers.add(d["actor"])
                    continue
                makers.add(d["actor"])
            elif d["kind"] == "approve_section" and judgement_counts:
                makers.add(d["actor"])
        return makers

    def approve_section(self, user: User, case_id: str, section_id: str, fingerprint: str, note: str = "") -> dict:
        if not user.can("section.approve"):
            raise Forbidden("your role cannot approve sections")
        with self.case_lock(case_id):
            snap = self._latest_raw(case_id)
            if not snap:
                raise Invalid("no version to review yet")
            sec = next((s for s in snap["note"]["sections"] if s["id"] == section_id), None)
            if not sec or sec["human_only"]:
                raise Invalid("unknown section, or a section only the approver can write")
            if sec["fingerprint"] != fingerprint:
                raise Invalid("the section changed since you opened it; reload and review again")
            ex = self._current_extraction(case_id)
            if SEC.get("maker_checker", True) and user.username in self._makers(self._decisions(case_id, snap["extraction_id"]), ex, judgement_counts=False):
                raise Forbidden("maker-checker: you prepared or resolved items in this cycle")
            self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="approve_section", exception_id=None,
                              action="approve", payload={"section": section_id, "fingerprint": fingerprint}, reason=note or "section reviewed",
                              actor=user.username, role=user.role, at=_now())
            self._audit(case_id, user.username, user.role, "section_approved", section_id, after=fingerprint, reason=note, version=snap["version"])
            return self._recompute_locked(case_id, user, f"{user.username} approved section {section_id}")

    def final_approve(self, user: User, case_id: str, body: dict) -> dict:
        if not user.can("case.approve"):
            raise Forbidden("only an approver can give final approval")
        with self.case_lock(case_id):
            snap = self._latest_raw(case_id)
            if not snap:
                raise Invalid("no version to review yet")
            decs = self._decisions(case_id, snap["extraction_id"])
            ex = self._current_extraction(case_id)
            if SEC.get("maker_checker", True) and user.username in self._makers(decs, ex, judgement_counts=True):
                raise Forbidden("maker-checker: you prepared or reviewed this cycle, so another approver must approve")
            if snap["gate"]["state"] == "withheld":
                raise Invalid("conclusion is withheld: " + "; ".join(snap["gate"]["reasons"]))
            pending = [s["id"] for s in snap["note"]["sections"] if not s["human_only"] and s["approval"]["state"] != "approved"]
            if pending:
                raise Invalid("sections not yet approved by the reviewer: " + ", ".join(pending))
            if body.get("note_fingerprint") != snap["note_fingerprint"]:
                raise Invalid("the note changed since you opened it; reload and review again")
            reco = (body.get("recommendation") or "").strip()
            if len(reco) < 20:
                raise Invalid("write the recommendation (at least 20 characters); the system never writes it")
            tested = parse_number(str(((snap.get("metrics") or {}).get("proposed_amount_cr") or {}).get("value")))
            if tested is None:
                raise Invalid("the proposed bid has not been tested against the policy; set the proposed bid first")
            amount = parse_number(str(body.get("amount") or "").replace("₹", "").replace("Cr", "").strip())
            if amount is None or abs(amount - tested) > AMOUNT_TOLERANCE:
                raise Invalid(f"policy was tested at ₹{tested.quantize(Decimal('0.01'))} Cr; change the proposed bid first")
            deviation = (body.get("deviation_ref") or "").strip()
            breaches = list(snap["gate"].get("breaches") or [])
            if snap["gate"]["state"] == "ready_with_breaches" and len(deviation) < 5:
                raise Invalid("this case carries policy or limit breaches (" + ", ".join(breaches) +
                              "): give the deviation approval reference (at least 5 characters)")
            payload = {"value": {"recommendation": reco[:4000], "amount": str(tested), "conditions": (body.get("conditions") or "")[:2000],
                                 "outcome": body.get("outcome"), "deviation_ref": deviation[:200] or None, "breaches": breaches},
                       "note_fingerprint": snap["note_fingerprint"]}
            self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="final_approve", exception_id=None,
                              action="approve", payload=payload, reason=reco[:500], actor=user.username, role=user.role, at=_now())
            self._audit(case_id, user.username, user.role, "final_approval", f"v{snap['version']}", after=payload["value"],
                        reason=reco[:500], version=snap["version"],
                        meta={"field": "proposed_amount_cr", "source_file": None, "pdf_page": None, "rhp_page": None, "original_value": None,
                              "revised_value": str(tested), "exception_type": None, "deviation_ref": deviation[:200] or None,
                              "breaches": breaches, "policy_status": snap["policy"].get("status")})
            return self._recompute_locked(case_id, user, f"{user.username} final approval")

    # ------------------------------------------------------------------ comments
    def comment(self, user: User, case_id: str, target: str, text: str) -> dict:
        if not user.can("comment.write"):
            raise Forbidden("your role cannot comment")
        text = (text or "").strip()
        if not text:
            raise Invalid("empty comment")
        self.store.insert(S.comments, case_id=case_id, target=(target or "")[:120], text=text[:4000], actor=user.username, role=user.role, at=_now())
        self._audit(case_id, user.username, user.role, "comment", target, after=text[:500])
        return {"ok": True}

    def comments(self, case_id: str) -> list[dict]:
        return [{k: r.get(k) for k in ("id", "target", "text", "actor", "role", "at")}
                for r in self.store.rows(S.comments, order=S.comments.c.id, case_id=case_id)]

    # ------------------------------------------------------------------ masking
    def mask(self, snap: dict, user: User) -> dict:
        """Bank-internal inputs, and everything derived from them or from policy parameters, are
        confidential: masked by lineage for lower clearances."""
        if user.cleared_for("confidential"):
            return snap
        return mask_snapshot(snap)


def _guess_issuer(idx) -> str | None:
    """The issuer's name as printed on the RHP cover (a line ending in LIMITED on the first pages)."""
    for i in range(1, 4):
        try:
            text = idx.text(i)
        except Exception:
            return None
        m = re.search(r"(?m)^\s*([A-Z][A-Z0-9&().,' -]{3,}?\bLIMITED)\s*$", text or "")
        if m:
            return m.group(1).title()
    return None
