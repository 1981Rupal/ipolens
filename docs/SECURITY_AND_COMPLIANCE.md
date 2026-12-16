# Security, risk and compliance

IPOLens is decision support. It never makes, recommends or executes an investment decision. The recommendation field can only be
written by a person with the approver role.

## Principles mapped to controls

| Concern | Control in this build | Where |
|---|---|---|
| Data stays in the bank | Runs fully on premise; the default LLM path is a self-hosted model (Ollama/vLLM). The Kubernetes NetworkPolicy is default-deny egress (database and in-cluster model server only). The UI loads nothing from the internet. | `deploy/k8s/ipolens.yaml`, `web/` |
| What may reach a model | Egress guard by confidentiality: external models see `public` documents only; on-prem models see `public` + `internal`; `restricted` (Investment Policy, CME exposures) never goes to any model. PII is masked before every call. | `config/sources.yaml → llm_egress`, `extract/llm_reader.py`, `security/masking.py` |
| Hallucination | Values are verified against the page, not trusted. Two independent readers. Tie-outs. Number guard on AI prose. The LLM never calculates and never applies policy. | `validate/evidence.py`, `extract/consensus.py`, `narrative/guard.py` |
| Prompt injection | The document is untrusted data. An injected instruction can at most produce a value, and that value still has to be found verbatim on the cited page. A test proves an injected value stays in review. | `tests/test_edge_cases.py::test_prompt_injection…` |
| Silent choices | A cross-source conflict or reader disagreement locks the field. The source hierarchy is shown, never applied automatically. | `review/exceptions.py` |
| Access control | Roles (analyst, reviewer, approver, auditor, admin) with permissions and clearance levels. Judgement calls are reserved for reviewers. Bank-internal inputs are masked for lower clearances. | `config/security.yaml`, `security/auth.py`, `service.py` |
| Maker-checker | The final approver cannot have run the extraction, resolved an exception or approved a section in the cycle. | `service.py → final_approve` |
| Integrity of records | Append-only decision and audit tables (DB triggers on SQLite and PostgreSQL); hash-chained audit with a verify endpoint; content-addressed document storage; per-version snapshot hash; approvals bound to content fingerprints. | `store/db.py` |
| Reproducibility | Pure, event-sourced recomputation; pinned Decimal context; LLM calls cached by prompt hash; config hash recorded in every version. | `pipeline.py`, `extract/llm/adapters.py` |
| Secrets | Only from the environment or a vault (ExternalSecret in Kubernetes). No keys in code or UI. Tokens are only accepted in the Authorization header, never in URLs. | `.env.example`, `api/app.py` |
| Web security | CSP `default-src 'self'`, X-Frame-Options DENY, no-referrer, nosniff, no-store on API responses; every value HTML-escaped; upload size and PDF-magic checks; encrypted or corrupt PDFs refused. | `api/app.py`, `ingest/pdf.py`, `web/app.js` |
| Container hardening | Non-root UID 10001, read-only root filesystem, no-new-privileges, all capabilities dropped, health checks. | `Dockerfile`, `docker-compose.yml`, `deploy/k8s` |

## Regulatory alignment (to be confirmed by AU's Compliance and Information Security teams)

- **Digital Personal Data Protection Act, 2023**: purpose limitation and data minimisation. Personal identifiers in RHPs are
  not needed for appraisal and are masked before model calls. Internal exposure data is masked by clearance.
- **RBI expectations on IT governance, information security, outsourcing of IT services and model risk**: an on-premise
  deployment avoids outsourcing customer or confidential data to a model vendor. Each model is a versioned, swappable component
  behind one adapter, with logged prompts, routed pages and measured accuracy (the evaluation harness is the model-validation
  evidence). Humans remain accountable for every decision.
- **SEBI ICDR**: the reader relies on disclosure sections that ICDR makes mandatory (restated financial summary, Basis for Offer
  Price, Capital Structure, The Offer). This is why one configuration serves many issuers.
- **Record keeping**: every output is reproducible from the stored extraction, configuration hash and decisions, and the audit
  trail exports to CSV/JSON for the bank's records-management system.

## Threat model (summary)

| Threat | Mitigation |
|---|---|
| A model invents a number | It cannot be verified without a verbatim excerpt on the page; the tie-outs and the code reader disagree with it |
| A tampered or re-issued RHP | The sha256 is registered; a new file is a new document and a new review cycle |
| An insider edits history | Triggers block UPDATE/DELETE; if a DBA bypasses them, the hash chain shows exactly where (tested) |
| A reviewer self-approves | Maker-checker; judgement roles; reasons required; fingerprinted approvals |
| Stale market data | Every snapshot carries source, tier, URL and retrieval time; staleness and date-only timestamps raise exceptions |
| Data exfiltration through the LLM | On-prem default, egress guard, NetworkPolicy, masking |
| A policy change applied silently | Policy is a versioned file with status and effective dates. An unapproved version withholds conclusions, and the version is stamped on every output |

## Known gaps (prototype)

- Demo users with local passwords stand in for the bank's IdP. Production expects OIDC/AD in front, and the role claim maps to `security.yaml`.
- Jobs run in an in-process thread pool. Production should use a queue (RQ/Celery on Redis) so extraction survives a restart.
- The PostgreSQL path (triggers, driver) is implemented but was not run in this environment, which had no Docker daemon. SQLite was tested end to end.
- OCR is wired through Tesseract in the Docker image. It was not exercised locally, where Tesseract is not installed; image-only pages are reported as an exception.
