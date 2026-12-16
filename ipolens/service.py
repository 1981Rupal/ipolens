"""Application service: the only place that changes state. The API is a thin layer over it.

Governance enforced here, not in the UI:
  * every decision needs a permission, an open exception, an allowed action and a reason
  * judgement calls (policy outcomes, policy-version acknowledgement, breaches) need a reviewer
  * maker-checker: the final approver cannot have prepared or resolved anything in the cycle
  * an approval is bound to the exact content it approved (fingerprint)
  * every state change writes a hash-chained audit event
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import os
import re
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from sqlalchemy import select

from .core.config import CASES_DIR, ROOT, dumps, load_registry, load_yaml
from .core.numbers import parse_date, parse_number
from .extract.llm.adapters import adapter_from_env
from .ingest.pdf import IngestError, ingest_pdf, validate_pdf_bytes
from .ingest.periods import detect_periods
from .pipeline import MODES, compute, extract
from .security.auth import SEC, User
from .store import db as S
from .validate.evidence import parse_ts

UPLOAD_CASES = Path(os.environ.get("IPOLENS_UPLOAD_CASES", ROOT / "var" / "cases"))
JUDGEMENT_TYPES = {"policy_review", "policy_version", "policy_breach"}
JUDGEMENT_ROLES = {"reviewer", "approver"}
MIN_REASON = 10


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

    def case_lock(self, case_id):
        with self._lock:
            return self._case_locks.setdefault(case_id, threading.Lock())

    # ------------------------------------------------------------------ cases
    def list_cases(self, user: User) -> list[dict]:
        out = []
        for c in self.store.rows(S.cases, order=S.cases.c.created_at):
            v = self.store.one(S.versions, order=S.versions.c.version, case_id=c["case_id"])
            s = (v or {}).get("snapshot") or {}
            out.append({"case_id": c["case_id"], "issuer": c["issuer"], "board": c["board"], "created_by": c["created_by"],
                        "created_at": c["created_at"], "version": (v or {}).get("version"), "summary": s.get("summary"),
                        "mode": s.get("mode"), "updated_at": (v or {}).get("created_at")})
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
                "bank_inputs": {k: None for k in ("proposed_bid_cr", "existing_group_exposure_cr", "issuer_limit_cr", "issuer_exposure_cr",
                                                  "annual_ipo_limit_cr", "annual_ipo_used_cr", "cme_limit_cr", "cme_used_cr")}}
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
            self.store.update_job(job_id, status="error", message=f"{type(e).__name__}: {e}"[:500], finished_at=_now())
            self.store.audit(case_id, "system", "system", "extraction_failed", job_id, after=str(e)[:300])

    def job(self, job_id: str) -> dict | None:
        return self.store.one(S.jobs, id=job_id)

    # ------------------------------------------------------------------ versions
    def _current_extraction(self, case_id) -> dict | None:
        return self.store.one(S.extractions, order=S.extractions.c.id, case_id=case_id)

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
            ex = self._current_extraction(case_id)
            if not ex:
                raise Invalid("run an extraction first")
            last = self.store.one(S.versions, order=S.versions.c.version, case_id=case_id)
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

    def latest(self, case_id: str, user: User) -> dict | None:
        if not user.can("case.read"):
            raise Forbidden("no read access")
        v = self.store.one(S.versions, order=S.versions.c.version, case_id=case_id)
        return self.mask(v["snapshot"], user) if v else None

    def version(self, case_id: str, version: int, user: User) -> dict | None:
        v = self.store.one(S.versions, case_id=case_id, version=version)
        return self.mask(v["snapshot"], user) if v else None

    def versions(self, case_id: str) -> list[dict]:
        return [{"version": r["version"], "created_at": r["created_at"], "created_by": r["created_by"], "trigger": r["trigger"],
                 "sha256": r["snapshot_sha256"], "decisions": r["decision_count"], "extraction_id": r["extraction_id"],
                 "open_exceptions": (r["snapshot"] or {}).get("summary", {}).get("exceptions_open"),
                 "conclusion": (r["snapshot"] or {}).get("gate", {}).get("state")}
                for r in self.store.rows(S.versions, order=S.versions.c.version, case_id=case_id)]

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

    # ------------------------------------------------------------------ decisions
    def decide(self, user: User, case_id: str, body: dict) -> dict:
        reason = (body.get("reason") or "").strip()
        if len(reason) < MIN_REASON:
            raise Invalid(f"a reason of at least {MIN_REASON} characters is required; it goes to the audit trail")
        snap = self.latest(case_id, user)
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
        if not user.can("exception.resolve"):
            raise Forbidden("your role cannot resolve exceptions")
        if x["type"] in JUDGEMENT_TYPES and user.role not in JUDGEMENT_ROLES:
            raise Forbidden(f"{x['type'].replace('_', ' ')} needs a reviewer's judgement")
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
                    n = int(body["pdf_page"])
                    if not 1 <= n <= len(self.doc(case_id).pages):
                        raise Invalid("pdf_page out of range")
                    payload["pdf_page"] = n
        elif action == "choose":
            cands = x.get("candidates") or []
            try:
                i = int(body.get("candidate"))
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
            need = x.get("needs_input")
            need = [need] if isinstance(need, str) else (need or [])
            if not isinstance(value, dict) or not need or set(value) - set(need) or any(k not in value for k in need):
                raise Invalid(f"supply exactly these inputs: {need}")
            payload["value"] = {k: str(self._typed(v, "INR Cr")) for k, v in value.items()}
            if any(parse_number(v) < 0 for v in payload["value"].values()):
                raise Invalid("exposure and limit amounts cannot be negative")
        elif action == "update_snapshot":
            if not isinstance(value, dict) or value.get("value") in (None, ""):
                raise Invalid("give value, source, url and retrieved_at")
            ts, prec = parse_ts(value.get("retrieved_at"))
            if ts is None or prec != "time":
                raise Invalid("retrieved_at must be a full timestamp, e.g. 2026-10-12T09:30:00+05:30")
            if ts > dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5):
                raise Invalid("retrieved_at is in the future")
            if not value.get("source"):
                raise Invalid("the source is required")
            payload.update(snapshot=x.get("snapshot"), value={"value": str(self._typed(value["value"], unit or "INR")), "source": value["source"],
                                                               "url": value.get("url"), "retrieved_at": ts.isoformat(), "tier": int(value.get("tier", 5))})
        self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="resolve", exception_id=xid, action=action,
                          payload=payload, reason=reason, actor=user.username, role=user.role, at=_now())
        before = x.get("value") if x.get("value") is not None else x["state"]
        self.store.audit(case_id, user.username, user.role, f"exception_{action}", xid, before=before,
                         after=payload.get("value", action), reason=reason, version=snap["version"])
        return self._recompute(case_id, user, f"{user.username} {action} {xid}")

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

    def approve_section(self, user: User, case_id: str, section_id: str, fingerprint: str, note: str = "") -> dict:
        if not user.can("section.approve"):
            raise Forbidden("your role cannot approve sections")
        snap = self.latest(case_id, user)
        sec = next((s for s in snap["note"]["sections"] if s["id"] == section_id), None)
        if not sec or sec["human_only"]:
            raise Invalid("unknown section, or a section only the approver can write")
        if sec["fingerprint"] != fingerprint:
            raise Invalid("the section changed since you opened it; reload and review again")
        self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="approve_section", exception_id=None,
                          action="approve", payload={"section": section_id, "fingerprint": fingerprint}, reason=note or "section reviewed",
                          actor=user.username, role=user.role, at=_now())
        self.store.audit(case_id, user.username, user.role, "section_approved", section_id, after=fingerprint, reason=note, version=snap["version"])
        return self._recompute(case_id, user, f"{user.username} approved section {section_id}")

    def final_approve(self, user: User, case_id: str, body: dict) -> dict:
        if not user.can("case.approve"):
            raise Forbidden("only an approver can give final approval")
        snap = self.latest(case_id, user)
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
        decs = self._decisions(case_id, snap["extraction_id"])
        makers = {d["actor"] for d in decs if d["kind"] in ("resolve", "approve_section")}
        ex = self._current_extraction(case_id)
        makers.add(ex["created_by"])
        if SEC.get("maker_checker", True) and user.username in makers:
            raise Forbidden("maker-checker: you prepared or reviewed this cycle, so another approver must approve")
        payload = {"value": {"recommendation": reco[:4000], "amount": (body.get("amount") or "")[:100],
                             "conditions": (body.get("conditions") or "")[:2000], "outcome": body.get("outcome")},
                   "note_fingerprint": snap["note_fingerprint"]}
        self.store.insert(S.decisions, case_id=case_id, extraction_id=snap["extraction_id"], kind="final_approve", exception_id=None,
                          action="approve", payload=payload, reason=reco[:500], actor=user.username, role=user.role, at=_now())
        self.store.audit(case_id, user.username, user.role, "final_approval", f"v{snap['version']}", after=payload["value"],
                         reason=reco[:500], version=snap["version"])
        return self._recompute(case_id, user, f"{user.username} final approval")

    def comment(self, user: User, case_id: str, target: str, text: str) -> dict:
        if not user.can("comment.write"):
            raise Forbidden("your role cannot comment")
        text = (text or "").strip()
        if not text:
            raise Invalid("empty comment")
        self.store.insert(S.comments, case_id=case_id, target=target[:120], text=text[:4000], actor=user.username, role=user.role, at=_now())
        self.store.audit(case_id, user.username, user.role, "comment", target, after=text[:500])
        return {"ok": True}

    def comments(self, case_id: str) -> list[dict]:
        return self.store.rows(S.comments, order=S.comments.c.id, case_id=case_id)

    # ------------------------------------------------------------------ masking
    def mask(self, snap: dict, user: User) -> dict:
        """Bank-internal inputs (CME exposures, limits) are confidential: masked for lower clearances."""
        if user.cleared_for("confidential"):
            return snap
        s = copy.deepcopy(snap)
        for v in s.get("inputs", {}).values():
            if v.get("value") is not None:
                v["value"] = "■■■"
        for l in s.get("policy", {}).get("limits", []):
            for k in ("limit", "used", "after", "headroom", "detail"):
                l[k] = "■■■"
        s["masked"] = True
        return s
