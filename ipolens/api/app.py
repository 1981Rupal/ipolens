"""IPOLens HTTP API (FastAPI). Thin: authentication, input shapes and HTTP errors only.
All rules live in ipolens.service and the engines."""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import pymupdf
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..core.config import CASES_DIR, ROOT, load_yaml, registry_summary
from ..core.numbers import number_variants
from ..ingest.pdf import ocr_available
from ..outputs import exports
from ..security.auth import (AUTH_MODE, ENV, THROTTLE, User, authenticate, demo_user_list, issue_token, proxy_user,
                             verify_token)
from ..service import Forbidden, Invalid, Service


# ---------------------------------------------------------------------------- logging (JSON, configured once)
class JsonFormatter(logging.Formatter):
    FIELDS = ("method", "path", "status", "ms", "user", "role", "case_id", "job_id", "client")

    def format(self, r: logging.LogRecord) -> str:
        d = {"ts": dt.datetime.fromtimestamp(r.created, dt.timezone.utc).isoformat(timespec="milliseconds"),
             "level": r.levelname, "logger": r.name, "msg": r.getMessage()}
        for k in self.FIELDS:
            if hasattr(r, k):
                d[k] = getattr(r, k)
        if r.exc_info:
            d["exc"] = self.formatException(r.exc_info)
        return json.dumps(d, ensure_ascii=False, default=str)


def configure_logging() -> logging.Logger:
    """One JSON handler on the 'ipolens' logger (the service and engines log under it). Idempotent,
    so re-imports and test clients do not stack handlers. Propagates, so pytest's caplog still sees it."""
    lg = logging.getLogger("ipolens")
    if not getattr(lg, "_ipolens_json", False):
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(JsonFormatter())
        lg.addHandler(h)
        lg.setLevel(os.environ.get("IPOLENS_LOG_LEVEL", "INFO").upper())
        lg._ipolens_json = True
    return lg


LOG = configure_logging()
ACCESS = logging.getLogger("ipolens.access")

_PROD = ENV == "production"
app = FastAPI(title="IPOLens", version="1.0.0", description="Evidence-first IPO appraisal copilot · decision support only",
              docs_url=None if _PROD else "/api/docs", redoc_url=None, openapi_url=None if _PROD else "/api/openapi.json")
SVC: Service | None = None
WEB = ROOT / "web"
MAX_UPLOAD = int(os.environ.get("IPOLENS_MAX_PDF_MB", "60")) * 1024 * 1024
_SVC_LOCK = threading.Lock()


def svc() -> Service:
    global SVC
    if SVC is None:
        with _SVC_LOCK:                 # first requests may arrive together; build the service once
            if SVC is None:
                SVC = Service()
    return SVC


@app.middleware("http")
async def security_headers(request: Request, call_next):
    t = time.time()
    try:
        resp = await call_next(request)
    except Exception:
        ACCESS.exception("unhandled error", extra={"method": request.method, "path": request.url.path,
                                                    "ms": round((time.time() - t) * 1000, 1)})
        raise
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                                               "script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
    resp.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else resp.headers.get("Cache-Control", "no-cache")
    ms = (time.time() - t) * 1000
    resp.headers["Server-Timing"] = f"app;dur={ms:.1f}"
    if request.url.path.startswith("/api"):
        u = getattr(request.state, "user", None)
        # path only: query strings may carry search text; tokens are never in URLs
        ACCESS.info("request", extra={"method": request.method, "path": request.url.path, "status": resp.status_code, "ms": round(ms, 1),
                                      "user": u.username if u else None, "role": u.role if u else None})
    return resp


@app.exception_handler(Forbidden)
async def _forbidden(_, e):
    return JSONResponse({"detail": str(e)}, status_code=403)


@app.exception_handler(Invalid)
async def _invalid(_, e):
    return JSONResponse({"detail": str(e)}, status_code=422)


def _identify(request: Request, authorization: str | None) -> tuple[User | None, str]:
    if AUTH_MODE == "proxy":
        return proxy_user(request.client.host if request.client else None, request.headers)
    # tokens only in the Authorization header, never in URLs (URLs end up in proxy logs)
    raw = (authorization or "").removeprefix("Bearer ").strip()
    u = verify_token(raw) if raw else None
    return u, "" if u else "sign in required"


def current_user(request: Request, authorization: str | None = Header(None)) -> User:
    u, why = _identify(request, authorization)
    if not u:
        raise HTTPException(401, why or "sign in required")
    request.state.user = u
    return u


def optional_user(request: Request, authorization: str | None = Header(None)) -> User | None:
    u, _ = _identify(request, authorization)
    if u:
        request.state.user = u
    return u


def need(u: User, perm: str, msg: str | None = None):
    if not u.can(perm):
        raise HTTPException(403, msg or f"your role does not have '{perm}'")


# ---------------------------------------------------------------------------- auth
class Login(BaseModel):
    username: str = Field(max_length=80)
    password: str = Field(max_length=256)      # bounds the PBKDF2 work an attacker can ask for


@app.post("/api/auth/login")
def login(body: Login):
    if AUTH_MODE != "token":
        raise HTTPException(404, "sign-in is handled by the bank's identity provider")
    wait = THROTTLE.retry_after(body.username)
    if wait:
        raise HTTPException(429, f"too many failed sign-ins for this user; try again in {wait} s", headers={"Retry-After": str(wait)})
    u = authenticate(body.username, body.password)
    if not u:
        n = THROTTLE.failed(body.username)
        if n == THROTTLE.limit:                 # one audit event per lock-out, not one per attempt
            svc().store.audit("-", body.username[:80], "-", "login_locked", body.username[:80],
                              after={"failures": n, "window_s": int(THROTTLE.window)})
        raise HTTPException(401, "wrong username or password")
    THROTTLE.succeeded(body.username)
    svc().store.audit("-", u.username, u.role, "login", u.username)
    return {"token": issue_token(u), "user": _user_json(u)}


def _user_json(u: User) -> dict:
    return {"username": u.username, "name": u.name, "role": u.role, "permissions": sorted(u.permissions), "clearance": u.clearance}


@app.get("/api/auth/demo-users")
def demo_users():
    return {"env": ENV, "auth": AUTH_MODE, "users": demo_user_list()}


@app.get("/api/me")
def me(u: User = Depends(current_user)):
    return _user_json(u)


def _configured_provider() -> str | None:
    p = os.environ.get("IPOLENS_LLM_PROVIDER", "none").strip().lower()
    return None if p in ("", "none", "off") else p


def _replay_cases() -> list[str]:
    out = []
    for cy in sorted(CASES_DIR.glob("*/case.yaml")):
        if (cy.parent / "llm_replay").is_dir():
            try:
                out.append(load_yaml(cy)["case_id"])
            except Exception:
                continue
    return out


@app.get("/api/health")
def health(u: User | None = Depends(optional_user)):
    """Unauthenticated: liveness only. Signed in: the details the workbench shows."""
    s = svc()
    if not u:
        return {"status": "ok"}
    from ..extract.llm.adapters import adapter_from_env
    try:
        a = adapter_from_env()
        llm = {"configured": bool(a), "name": a.name if a else None, "locality": a.locality if a else None}
    except Exception as e:
        llm = {"configured": False, "name": None, "locality": None, "error": str(e)[:200]}
    replay = _replay_cases()
    llm.update(replay_available=bool(replay), replay_cases=replay)
    return {"status": "ok", "env": ENV, "auth": AUTH_MODE, "db": s.store.engine.dialect.name, "ocr": ocr_available(), "llm": llm,
            "public_demo": os.environ.get("IPOLENS_PUBLIC_DEMO") == "1", "uploads": os.environ.get("IPOLENS_ALLOW_UPLOAD", "1") == "1"}


# ---------------------------------------------------------------------------- cases
@app.get("/api/cases")
def cases(u: User = Depends(current_user)):
    return svc().list_cases(u)


@app.post("/api/cases")
async def upload_case(file: UploadFile = File(...), issuer: str = Form(""), board: str = Form("mainboard"),
                      exchanges: str = Form("NSE,BSE"), u: User = Depends(current_user)):
    if os.environ.get("IPOLENS_ALLOW_UPLOAD", "1") != "1":
        raise HTTPException(403, "uploads are disabled on the public demo; run IPOLens locally or in the bank to appraise a new RHP")
    need(u, "case.create", "your role cannot create cases")
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "file too large")
    name = re.sub(r"[^\w.\- ]", "_", file.filename or "upload.pdf")[:120]
    # PDF parsing (and OCR) is CPU-bound: run it in the worker pool so one upload never freezes the server
    return await run_in_threadpool(svc().create_from_upload, u, data, name, issuer.strip()[:200] or None, board,
                                   [x.strip()[:10] for x in exchanges.split(",") if x.strip()][:5])


@app.get("/api/cases/{case_id}")
def case(case_id: str, version: int | None = None, u: User = Depends(current_user)):
    need(u, "case.read", "no read access")
    s = svc().version(case_id, version, u) if version else svc().latest(case_id, u)
    reg = svc().registry(case_id)
    return {"case_id": case_id, "config": registry_summary(reg), "snapshot": s, "comments": _comments(case_id),
            "versions": svc().versions(case_id), "document": _doc_meta(case_id)}


def _doc_meta(case_id):
    d = svc().doc(case_id)
    r = d.record
    return {"file_name": r.file_name, "sha256": r.sha256, "pages": r.page_count, "page_offset": r.page_offset, "doc_type": r.doc_type,
            "version_date": r.version_date, "confidentiality": r.confidentiality, "ocr_engine": r.ocr_engine,
            "needs_ocr_unavailable": r.needs_ocr_unavailable, "source_owner": r.source_owner, "ingested_at": r.ingested_at}


class RunBody(BaseModel):
    mode: str = "pattern"
    provider: str | None = None


def allowed_providers(case_id: str) -> list[str]:
    """The run may use the provider the bank configured, plus the recorded on-prem replay when the
    case ships one. A user can never route a case to a model the deployment did not configure."""
    out = []
    p = _configured_provider()
    if p:
        out.append(p)
    if (svc().registry(case_id).case_dir / "llm_replay").is_dir():
        out.append("replay")
    return out


@app.post("/api/cases/{case_id}/runs")
def run(case_id: str, body: RunBody, u: User = Depends(current_user)):
    provider = (body.provider or "").strip().lower() or None
    if provider:
        allowed = allowed_providers(case_id)
        if provider not in allowed:
            raise HTTPException(422, f"provider '{provider}' is not configured for this deployment"
                                     + (f" (allowed: {', '.join(allowed)})" if allowed else "; use the pattern reader"))
    return {"job_id": svc().start_extraction(u, case_id, body.mode, provider)}


@app.get("/api/jobs/{job_id}")
def job(job_id: str, u: User = Depends(current_user)):
    need(u, "case.read", "no read access")
    j = svc().job(job_id)
    if not j:
        raise HTTPException(404, "no such job")
    return j


@app.get("/api/cases/{case_id}/versions/diff")
def diff(case_id: str, a: int, b: int, u: User = Depends(current_user)):
    need(u, "case.read", "no read access")
    return svc().diff(case_id, a, b)


def safe_url(url) -> bool:
    if not isinstance(url, str) or len(url) > 2000 or re.search(r"[\s\x00-\x1f\x7f]", url):
        return False
    p = urlparse(url)
    return p.scheme.lower() in ("http", "https") and bool(p.netloc)


class Decision(BaseModel):
    exception_id: str
    action: str
    reason: str
    value: object | None = None
    field: str | None = None
    candidate: int | None = None
    pdf_page: int | None = None


@app.post("/api/cases/{case_id}/decisions")
def decide(case_id: str, body: Decision, u: User = Depends(current_user)):
    if body.action == "update_snapshot" and isinstance(body.value, dict) and body.value.get("url") not in (None, ""):
        if not safe_url(body.value["url"]):
            raise HTTPException(422, "the source URL must be an http:// or https:// address")
    s = svc().decide(u, case_id, body.model_dump())
    return {"version": s["version"], "summary": s["summary"]}


class SectionApproval(BaseModel):
    fingerprint: str
    note: str = ""


@app.post("/api/cases/{case_id}/sections/{section_id}/approve")
def approve_section(case_id: str, section_id: str, body: SectionApproval, u: User = Depends(current_user)):
    s = svc().approve_section(u, case_id, section_id, body.fingerprint, body.note)
    return {"version": s["version"]}


class FinalApproval(BaseModel):
    recommendation: str
    amount: str = ""
    conditions: str = ""
    outcome: str | None = None
    note_fingerprint: str
    deviation_ref: str | None = None


@app.post("/api/cases/{case_id}/approve")
def approve(case_id: str, body: FinalApproval, u: User = Depends(current_user)):
    s = svc().final_approve(u, case_id, body.model_dump())
    return {"version": s["version"], "state": s["summary"]["case_state"]}


def _service_method(name: str):
    m = getattr(svc(), name, None)
    if m is None:
        raise HTTPException(501, f"{name} is not available in this build")
    return m


class ChallengeBody(BaseModel):
    reason: str


@app.post("/api/cases/{case_id}/fields/{field_key}/challenge")
def challenge(case_id: str, field_key: str, body: ChallengeBody, u: User = Depends(current_user)):
    s = _service_method("challenge_field")(u, case_id, field_key, body.reason)
    return {"version": s["version"], "summary": s["summary"]}


class InputBody(BaseModel):
    key: str
    value: object | None = None
    reason: str


@app.post("/api/cases/{case_id}/inputs")
def update_input(case_id: str, body: InputBody, u: User = Depends(current_user)):
    s = _service_method("update_input")(u, case_id, body.key, body.value, body.reason)
    return {"version": s["version"], "summary": s["summary"]}


COMMENT_TARGET = re.compile(r"^(field|section|exception):[\w.\-:]{1,110}$")


class CommentBody(BaseModel):
    target: str
    text: str


def _comments(case_id: str) -> list[dict]:
    return [{"target": c["target"], "text": c["text"], "actor": c["actor"], "role": c["role"], "at": c["at"]} for c in svc().comments(case_id)]


@app.get("/api/cases/{case_id}/comments")
def list_comments(case_id: str, u: User = Depends(current_user)):
    need(u, "case.read", "no read access")
    svc().registry(case_id)                  # unknown case -> 422
    return _comments(case_id)


@app.post("/api/cases/{case_id}/comments")
def comment(case_id: str, body: CommentBody, u: User = Depends(current_user)):
    if not COMMENT_TARGET.match(body.target or ""):
        raise HTTPException(422, "target must be field:<key>, section:<id> or exception:<id>")
    svc().registry(case_id)
    return svc().comment(u, case_id, body.target, body.text)


# ---------------------------------------------------------------------------- evidence viewer
@app.get("/api/cases/{case_id}/pages/{pdf_page}.png")
def page_png(case_id: str, pdf_page: int, highlight: str | None = None, unit: str = "", excerpt: str | None = None,
             zoom: float = 1.6, u: User = Depends(current_user)):
    """Renders the real RHP page server-side and draws boxes around the value, using the excerpt
    to pick the right occurrence when the value appears more than once on the page."""
    need(u, "case.read", "no read access")
    d = svc().doc(case_id)
    if not 1 <= pdf_page <= d.record.page_count:
        raise HTTPException(404, "page out of range")
    zoom = max(0.8, min(zoom, 3.0))
    highlight = (highlight or "")[:300] or None
    excerpt = (excerpt or "")[:300] or None
    doc = d.open()
    try:
        pg = doc[pdf_page - 1]
        hits = []
        if highlight:
            needles = number_variants(highlight) if unit not in ("text", "date", "") else [highlight]
            if unit == "date":
                needles = [highlight]
            for n in sorted(set(needles), key=len, reverse=True):
                if len(n) >= 2:
                    hits = pg.search_for(n)
                    if hits:
                        break
            if not hits and unit in ("text", ""):
                words = [w for w in re.split(r"[\s;,()]+", highlight) if len(w) > 3][:3]
                for w in words:
                    hits += pg.search_for(w)
            if hits and excerpt and len(hits) > 1:
                anchor = pg.search_for(excerpt[:30].strip())
                if anchor:
                    a = anchor[0]
                    hits = sorted(hits, key=lambda r: abs(r.y0 - a.y0) + (0 if r.y0 >= a.y0 - 2 else 1000))[:1]
        for r in hits[:6]:
            annot = pg.add_rect_annot(r + (-2, -2, 2, 2))
            annot.set_colors(stroke=(0.78, 0.26, 0.09), fill=(0.78, 0.26, 0.09))
            annot.set_opacity(0.28)
            annot.update()
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), annots=True)
        return Response(pix.tobytes("png"), media_type="image/png", headers={"X-Highlights": str(len(hits))})
    finally:
        doc.close()


# ---------------------------------------------------------------------------- outputs
_INPUT_ACTION = re.compile(r"(supply_input|update_input|input_update|input_updated)")


def audit_events_for(case_id: str, u: User) -> list[dict]:
    """Audit events as this viewer may see them. Prefers the service's lineage-aware masking; the
    fallback here still hides bank-internal inputs from viewers below 'confidential'."""
    m = getattr(svc(), "audit_events", None)
    if m is not None:
        return m(case_id, u)
    events = svc().store.audit_events(case_id)
    if u.cleared_for("confidential"):
        return events
    out = []
    for e in events:
        e = dict(e)
        if _INPUT_ACTION.search(e.get("action") or ""):
            e["before"], e["after"] = "■■■", "■■■"
            if e.get("meta"):
                e["meta"] = "■■■"
        out.append(e)
    return out


@app.get("/api/cases/{case_id}/export/{kind}")
def export(case_id: str, kind: str, version: int | None = None, u: User = Depends(current_user)):
    need(u, "export.download", "no export permission")
    if kind not in exports.KINDS:
        raise HTTPException(404, f"unknown export '{kind[:40]}'")
    snap = svc().version(case_id, version, u) if version else svc().latest(case_id, u)
    if not snap:
        raise HTTPException(404, "no version yet")
    events = audit_events_for(case_id, u) if kind.startswith("audit") else None
    data, name, mime = exports.render(kind, snap, svc().registry(case_id), events=events, viewer=u)
    name = re.sub(r"[^\w.\-]", "_", name)[:150]
    svc().store.audit(case_id, u.username, u.role, "export", name, after={"version": snap["version"], "sha256": exports.sha(data)})
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/cases/{case_id}/audit")
def audit(case_id: str, u: User = Depends(current_user)):
    if not (u.can("audit.read") or u.can("case.read")):
        raise HTTPException(403, "no audit access")
    return audit_events_for(case_id, u)


@app.get("/api/audit/verify")
def verify(u: User = Depends(current_user)):
    need(u, "audit.verify", "verifying the audit chain needs the audit.verify permission")
    return svc().store.verify_chain()


@app.get("/api/config/{case_id}")
def config(case_id: str, u: User = Depends(current_user)):
    need(u, "config.read", "reading the policy configuration needs the config.read permission")
    reg = svc().registry(case_id)
    pol = Path(ROOT / "config" / "policy" / f"{reg.policy['policy_id']}-{reg.policy['version']}.yaml")
    return {"summary": registry_summary(reg), "policy_yaml": pol.read_text(encoding="utf-8") if pol.exists() else "",
            "metrics": [{"id": m["id"], "label": m["label"], "formula": m["formula"], "unit": m.get("unit")} for m in reg.metrics],
            "sources": reg.sources.get("hierarchy")}


# ---------------------------------------------------------------------------- web app
if WEB.exists():
    app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/favicon.ico")
def favicon():
    return FileResponse(WEB / "favicon.svg", media_type="image/svg+xml")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")
