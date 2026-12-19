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

| Requirement | Where it applies | IPOLens control |
|---|---|---|
| **RBI, Guidance on Responsible Adoption of AI in the Financial Sector, 2026** (RBI/2026-27/327, 10 Dec 2026): human involvement, documentation and AI inventory, third-party and generative AI, monitoring and independent review | The LLM reader and AI narrative | AI only reads and drafts; code computes; a person decides every judgement, section and recommendation. Each run records the model, routed pages and prompt hashes. The harness is the validation evidence, and the model is a swappable adapter. |
| **RBI, Guidance on Regulatory Principles for Model Risk Management, 2026** (3 Dec 2026), including third-party models and models that use AI | Extraction models and the calculation engine | Two independent readers with measured accuracy against a hand-labelled gold set; consensus and evidence checks; versioned configuration and policy hashes stamped on every output; reproducible versions; degraded-model runs are labelled, never silent. |
| **RBI (Small Finance Banks – Managing Risks in Outsourcing) Directions, 2025** | Hosted models or hosting | The default model is on-premise; an egress guard sends only public RHP text to an external model; bank inputs and policy parameters never reach any model; NetworkPolicy denies egress by default. |
| **Digital Personal Data Protection Act, 2023** | Personal data in the RHP; bank users in the audit trail | Personal data in an RHP is published under a legal obligation and is likely outside the Act under s.3(c)(ii)(B); it is still masked (PAN, Aadhaar, e-mail, phone, DIN) before model calls. Bank users' identities in the audit trail are personal data: they are kept for the record-keeping purpose only and are subject to the bank's retention schedule. |
| **SEBI ICDR Regulations, 2018** | Reading the RHP | The reader relies on disclosure sections that ICDR makes mandatory (restated financial summary, Basis for Offer Price, Capital Structure, The Offer). This is why one configuration serves many issuers. |
| **Record keeping and audit** | Every output | Every version is reproducible from the stored extraction, configuration hash and decisions. The audit trail is append-only and hash-chained, and it exports to CSV/JSON. |

Titles and dates of the RBI documents were checked on rbi.org.in. Mapping to their individual clauses is for AU's Compliance team to confirm.

## Threat model (summary)

| Threat | Mitigation |
|---|---|
| A model invents a number | It cannot be verified without a verbatim excerpt on the page; the tie-outs and the code reader disagree with it |
| A tampered or re-issued RHP | The sha256 is registered; a new file is a new document and a new review cycle |
| An insider edits history | Triggers block UPDATE/DELETE on audit, decisions, versions and extractions. With `IPOLENS_AUDIT_KEY` held in a vault, the chain is an HMAC, so a DBA who drops the triggers cannot recompute it; verification also re-hashes every stored version against its audit event (tested). Anchor the chain head daily in WORM storage for full assurance |
| A preparer self-approves | The analyst cannot approve sections or acknowledge breaches; maker-checker at final approval; judgement roles; reasons required; fingerprinted approvals; the approved amount must equal the tested amount |
| Stale market data | Every snapshot carries source, tier, URL and retrieval time; staleness and date-only timestamps raise exceptions |
| Data exfiltration through the LLM | On-prem default, egress guard on extraction **and** narrative (bank inputs and policy-derived figures are never sent), NetworkPolicy, masking |
| Formula injection in exports | Any user or document text that starts with = + - @ is escaped in the Excel Working and CSVs; only engine formulas are formulas |
| A policy change applied silently | Policy is a versioned file with status and effective dates. An unapproved version withholds conclusions, and the version is stamped on every output |

## Known gaps (prototype)

- Sign-in: demo users stand in for the bank's IdP. `IPOLENS_AUTH=proxy` accepts identity and groups from an authenticating proxy (for example oauth2-proxy in front of AD/OIDC), only from `IPOLENS_TRUSTED_PROXIES`, with groups mapped to roles in `config/idp.yaml`. A direct OIDC token check is not built.
- Jobs run in an in-process thread pool with one worker per container; stale jobs are marked interrupted at start-up. Production should use a queue so extraction survives a restart.
- PostgreSQL (with its triggers) and Tesseract OCR were verified in the Docker image by the review panel. A fully scanned RHP has not been tested.
- There is no login lockout beyond a per-user throttle (5 failures in 5 minutes); production relies on the IdP.
