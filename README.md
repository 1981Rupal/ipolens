# IPOLens · evidence-first IPO appraisal platform
> **For judges:** [Judges' guide (PDF, 9 pages)](docs/judges/IPOLens_Judges_Guide.pdf): architecture, workflows, AI design, security and compliance, evaluation, feasibility. **Demo video (7 min):** [release v1.0-round3](https://github.com/1981Rupal/ipolens/releases/tag/v1.0-round3).

**AUreka · AU Small Finance Bank · Use Case 2: AI-Powered IPO Note and Investment Working Automation**
*Concept for AU SFB · not an official AU product · decision support only: IPOLens never makes or executes an investment decision.*

> From a 554-page Red Herring Prospectus to a reviewed Investment Committee note, with every number traced to its page.
> **AI reads and writes. Code computes and checks. Humans decide.**

This repository is a **production-shaped prototype**: the successor to the idea-round static proof of concept, built as a
service that can run inside the bank's perimeter. It has a Python engine, a REST API, a reviewer workbench, an evidence
store, an evaluation harness and 147 automated tests. It is proven on one IPO (Tonbo Imaging); see *Honest limits*.

**Live demo:** https://ipolens-platform.vercel.app · sign in with any demo role on the first page, then press **Run** as the analyst to start a fresh review cycle.
It runs on a free serverless plan (Mumbai region) with the public Tonbo RHP. Uploads are off. *Code + LLM (recorded on-prem run)* replays the answers our local `qwen3.5:4b` gave, so the two-reader consensus can be seen without a GPU. Sign in as **observer** to see confidential bank inputs masked. The local and Docker setups below are complete.

| Exceptions first | Every value on its real page |
|---|---|
| ![Exception queue](docs/screenshots/exceptions.png) | ![Evidence viewer](docs/screenshots/evidence.png) |
| **Approved note, human recommendation** | **Hash-chained audit and versions** |
| ![IC note](docs/screenshots/note_reco.png) | ![Audit trail](docs/screenshots/audit.png) |

---

## Measured results (Tonbo Imaging RHP, 554 pages)

All numbers below come from `python -m ipolens.eval.harness`. The scorecards are in [`reports/`](reports/).

| | Code reader only | On-prem LLM only (`qwen3.5:4b`, laptop) | **Code + LLM (consensus)** | Gate |
|---|---|---|---|---|
| Critical fields correct (vs 56 hand-labelled) | **100%** | 96.4% | 98.2% (1 disagreement left to the reviewer) | ≥95% |
| All 91 gold fields correct | 100% | 89.0% | 98.9% | |
| Evidence valid: verbatim excerpt on the cited page, value inside it | **100%** | 29.7% | 98.9% | 100% |
| Fields verified with no human touch | 100% | 29.7% | 94.5% | |
| Calculation accuracy vs independent exact arithmetic | **100%** | 100% | **100%** | 100% |
| Metrics computed / tie-outs passing | 60/60 · 14/14 | 50/60 · 11 pass, 3 skipped | 60/60 · 14/14 | |
| IC note sections populated | 100% | 100% | 100% | ≥90% |
| Machine time to first draft | 2.3 s | + 140 s model time | 2.2 s + 140 s model time | |

Re-run on 19 Dec 2026 after the review-panel fixes. **The code reader is the default and meets every bar.** The LLM columns use a
4-billion-parameter model on a laptop CPU. Its answers are recorded in `data/cases/tonbo/llm_replay/`, so the live demo can replay them
(mode *Code + LLM, recorded*) and show the same result without a GPU.

**What this shows.** A small local model reads the values well (54 of 56 critical values right) but rarely quotes verbatim, so on its
own it would send most fields to a human. With both readers, agreement is evidence and disagreement is a lock: the model's credit-rating
wording differed from the code reader's, so IPOLens left that field for a person instead of choosing one. It never picks silently.
The 100% evidence bar is met by the code reader; in the combined mode, the one unresolved field is exactly the one a reviewer sees.

**Honest limits.**
- There is one gold set, and the deterministic reader's table and regex patterns were written against this RHP. The Tonbo score
  therefore proves correctness, not generalisation. The next step is a second hand-labelled RHP, which needs config only (see
  [docs/ADDING_AN_IPO.md](docs/ADDING_AN_IPO.md)).
- Bank policy clause numbers are placeholders, and the system itself raises that as an exception.
- Time saved for a person (the problem statement's ≥60% gate) is **not yet measured**. The *Cycle time* panel in Audit &
  versions records run → exceptions resolved → sections approved → final approval per role, ready for a timed pilot.
- Not every input in the problem statement's package reached us (the data package download failed). What is used:

| Input in the problem statement | How IPOLens uses it today |
|---|---|
| Tonbo RHP (554 pages) | Ingested, checksummed, every field cited to its page |
| NSE issue information, post-anchor parameters, anchor letter | Not received. Price band, lot and anchor figures come from dated public snapshots (`snapshots.yaml`, tier 5), flagged for missing retrieval times |
| Price-band adverts (scanned) | Not received. OCR (Tesseract) is in the Docker image and was run on the RHP's 3 image-only pages |
| Investment Policy extract (scanned) | Not received. The seven checks and limits from the problem statement are encoded as a versioned policy file marked *draft*, which withholds the conclusion until confirmed |
| CME summary as on 30-Sep-2026 | Not received. Entered by the analyst as bank inputs with a reason (masked below *confidential* clearance) |
| Sample IPO Working and IC note | Not received. Outputs follow the problem statement's required contents; the bank's templates can replace ours |
| Rating rationale | Not used (licensing) |

---

## What a DCM desk gets

| Problem statement asks for | Where it is |
|---|---|
| **Task 1 · Ingestion**: ID, type, version, owner, confidentiality, checksum, timestamp; OCR; time-stamped snapshots | `ipolens/ingest/pdf.py`, `config/sources.yaml`, `data/cases/*/snapshots.yaml` |
| **Task 2 · Extraction with citations**: value, unit, period, file, page, confidence, status; missing flagged, never fabricated | two independent readers `extract/pattern.py` + `extract/llm_reader.py`, merged in `extract/consensus.py`, verified in `validate/evidence.py` |
| **Task 3 · Source hierarchy and exceptions**: never pick silently; reviewer value, reason, source and time recorded | `config/checks.yaml → cross_source`, `review/exceptions.py`, `service.py → decide()` |
| **Task 4 · Calculations and policy**: formula, inputs, lineage; unrounded; division by zero, negative denominators, non-comparable periods; 7 checks + limits with utilisation and headroom; block conclusion when uncertain | `config/metrics.yaml` + `calc/engine.py` (exact Decimal); `config/policy/*.yaml` + `policy/engine.py` |
| **Task 5 · IPO Working + IC note**: configurable templates, Mainboard and SME, facts/calcs/AI labelled, every fact cited, unavailable items marked | `outputs/exports.py`, `narrative/note.py`, `config/ic_note.yaml` |
| **Task 6 · Review, versions, audit**: comment, correct with reason, approve, regenerate without overwriting; audit export; access control and masking | comments on fields, sections and exceptions; a reviewer can **challenge** any value; event-sourced versions (`pipeline.py`); hash-chained append-only store (`store/db.py`); RBAC, maker-checker and masking by data lineage (`security/`, `service.py`) |

**Outputs per version:** IPO Working (.xlsx), IC note (.docx and .pdf), exception report (.csv), audit trail (.csv/.json), lineage (.json), full snapshot (.json).

## What makes it different

1. **Two independent readers, machine four-eyes.** A deterministic code reader (table rows, regexes, typography) and an LLM
   reader extract the same fields. Agreement is evidence. Disagreement locks the field until a person chooses.
2. **Nothing is trusted until it is found on the page.** A value is *verified* only if its excerpt is on the cited page of the
   checksummed document, the value is inside that excerpt, and context checks pass: the table header confirms the period
   columns, the unit marker reads "₹ million", and all mentions in the document agree. An invented number fails this check (numbers match on token boundaries).
3. **The RHP checks itself.** 14 tie-outs, including revenue + other income = total income, equity + liabilities = total assets,
   EPS × shares ≈ PAT, computed RoE = RoNW disclosed in the RHP, mean of the peer table = the RHP's stated industry P/E, and
   anchor filing price = cap price. A failed tie-out pulls its fields back into review.
4. **The conflict explains itself.** The ₹852.18 Cr vs ₹852.09 Cr issue-size conflict is raised, never auto-resolved, and code
   shows the gap equals 14,000 employee shares × ₹65 discount. A person still decides.
5. **Exact arithmetic, live Excel.** Metrics are computed in exact decimal on unrounded inputs. The same formulas are written
   into Excel over *named cells*: `=offer_shares*price_band_high/CRORE` reads like the registry. Each formula has an engine
   value and a parity check beside it.
6. **Policy as code, with honest uncertainty.** Seven checks and three limits come from a versioned YAML. The outcomes are
   pass / fail / conditional / manual review / pending / monitor / not applicable. A missing input is *pending*, never pass. An
   unapproved policy version or unmapped clause withholds the conclusion. A failed rule can be acknowledged but never turned into a pass.
7. **Event-sourced review.** A correction is an appended decision. Every version is recomputed from the untouched extraction
   plus all decisions, so any version can be reproduced bit for bit, and two versions can be diffed.
8. **Approvals bound to content.** A section approval stores the section's fingerprint. If anything in it changes later, the
   section re-opens automatically. Final approval requires the approver role, all sections approved, an open gate, a
   human-written recommendation and **maker-checker** (the approver cannot have prepared or reviewed the cycle). Sections are
   approved by the reviewer, never by the person who prepared them. The approved amount must equal the amount the policy
   was tested at, and a policy breach needs a reviewer's acknowledgement and a deviation approval reference.
9. **Tamper-evident audit.** Audit, decision, version and extraction tables reject UPDATE and DELETE at the database level.
   Every event hashes its predecessor (HMAC with a vault-held key when `IPOLENS_AUDIT_KEY` is set), the chain is serialised
   in the database across workers, and verification also re-hashes every stored version against its audit event.
10. **Bank-grade LLM hygiene.** Locate first, then read: BM25 routing sends about 5 pages, not 554. PII (PAN, Aadhaar, e-mail,
    phone, DIN) is masked before any call. An egress guard sends only `public` documents to external models; restricted
    inputs (policy, CME) never reach any model. The document is treated as untrusted (prompt-injection resistant: the model's answer only counts if its excerpt is found on the page). Every
    call is cached by prompt hash for reproducibility. A number guard blocks any AI sentence containing a number that is not
    a verified fact or calculation.

## Quick start

```bash
python -m venv .venv && .venv/Scripts/activate        # Windows (use bin/activate on Linux/macOS)
pip install -r requirements-dev.txt
pytest                                                # 147 tests
uvicorn ipolens.api.app:app --port 8000               # open http://localhost:8000
python -m ipolens.eval.harness --case tonbo --reader pattern
```

To use an on-prem LLM as the second reader (Ollama shown; vLLM works through `openai_compat`):

```bash
ollama pull qwen3.5:4b
set IPOLENS_LLM_PROVIDER=ollama   &  set IPOLENS_LLM_MODEL=qwen3.5:4b      # PowerShell: $env:IPOLENS_LLM_PROVIDER="ollama"
```

Docker (app + PostgreSQL; add `--profile onprem-llm` for a model server):

```bash
cp .env.example .env   # set IPOLENS_SECRET
docker compose up --build
```

## Five-minute walkthrough

The full script is in [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md).

1. Sign in as **Asha (analyst)**, open *Tonbo Imaging*, choose *Deterministic reader*, press **Run**. A first draft appears in seconds (about 10 s on a laptop, including reading the PDF): 91/91 verified, 60 metrics, 14/14 tie-outs, conclusion **withheld**.
2. **Exceptions**: the issue-size conflict with its code explanation. Choose the RHP value with a reason. Supply the CME exposure for the ₹50 Cr group cap.
3. Click any page link: the real RHP page renders with the value highlighted, beside the excerpt and every check.
4. Sign in as **Rohan (reviewer)**: record the judgement on the Q1 stub-period loss, acknowledge the unmapped policy clauses, approve the note sections (the analyst cannot).
5. Sign in as **Meera (approver)**: write the recommendation and approve the amount the policy was tested at. Download the Excel Working and the Word note. Open **Audit & versions**: the hash chain is intact, and you can diff v1 against the approved version.

## Repository map

```
config/            everything that changes per IPO or per policy (no code change needed)
  fields.yaml        field catalogue, reader patterns, tables, outlines, peer table
  metrics.yaml       60 metrics as formulas (templated by period)
  checks.yaml        tie-outs, cross-source checks, engine signals
  policy/            versioned Investment Policy rules and limits
  sources.yaml       source hierarchy, confidentiality, LLM egress, staleness, market-input catalogue
  security.yaml      roles, permissions, clearance, maker-checker
  ic_note.yaml       IC note sections
data/cases/tonbo/  case.yaml, RHP, snapshots, hand-labelled gold set (91 fields)
ipolens/           engine (ingest, extract, validate, calc, policy, narrative, outputs, review, store, security), service, API, eval
web/               reviewer workbench (no external dependencies: runs air-gapped)
tests/             147 tests: accuracy, formulas, edge cases, governance, tamper detection
reports/           measured scorecards
deploy/k8s/        reference manifests with default-deny egress
docs/              architecture, security and compliance, deployment, evaluation, ADRs, demo script
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md): modules M1–M7, data model, lineage, event sourcing
- [Security, risk and compliance](docs/SECURITY_AND_COMPLIANCE.md): data residency, DPDP Act, RBI guidance on IT, outsourcing and model risk, threat model
- [Deployment](docs/DEPLOYMENT.md): laptop, Docker, bank Kubernetes, air-gapped, on-prem LLM sizing, scaling
- [Evaluation](docs/EVALUATION.md): method, results, what is and is not proven
- [Adding an IPO](docs/ADDING_AN_IPO.md): config-only onboarding, SME specifics
- [Architecture decisions](docs/adr/)

## Licence

Code: [MIT](LICENSE). The Tonbo RHP is a public SEBI filing included unmodified for evaluation; see [data/cases/tonbo/NOTICE.md](data/cases/tonbo/NOTICE.md).
