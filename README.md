# IPOLens · evidence-first IPO appraisal platform

**AUreka · AU Small Finance Bank · Use Case 2: AI-Powered IPO Note and Investment Working Automation**
*Concept for AU SFB · not an official AU product · decision support only: IPOLens never makes or executes an investment decision.*

> From a 554-page Red Herring Prospectus to a reviewed Investment Committee note, with every number traced to its page.
> **AI reads and writes. Code computes and checks. Humans decide.**

This repository is the production-shaped successor to the static proof of concept at
[huggingface.co/spaces/RupalSharma/ipolens](https://huggingface.co/spaces/RupalSharma/ipolens). It is a deployable
service that runs inside the bank's perimeter. It has a Python engine, a REST API, a reviewer workbench, an evidence store,
an evaluation harness and 86 automated tests.

**Live demo:** https://ipolens-platform.vercel.app · sign in with any demo role on the first page, then press **Run** as the analyst to start a fresh review cycle.
It is a shared public instance on a free serverless plan (Mumbai region) with the public Tonbo RHP: review state can reset, uploads and the LLM reader are off. The local and Docker setups below are persistent and complete.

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
| Critical fields correct (vs 56 hand-labelled) | 100% | 98.2% | **100%** | ≥95% |
| All 91 gold fields correct | 100% | 90.1% | **100%** | |
| Evidence valid: verbatim excerpt on the cited page, value inside it | 100% | 33.0% | **100%** | 100% |
| Fields verified with no human touch | 100% | 33.0% | **95.6%** | |
| Calculation accuracy vs independent exact arithmetic | 100% | 100% | **100%** | 100% |
| Metrics computed / tie-outs passing | 60/60 · 14/14 | 50/60 · 10 pass, 4 skipped | **60/60 · 14/14** | |
| IC note sections populated | 100% | 100% | **100%** | ≥90% |
| Machine time to first draft | 2.1 s | + 198 s model time | 2.1 s + 198 s | |

**What this shows.** A small local model reads well, getting 55 of 56 critical values right, but it rarely quotes verbatim.
On its own it would send two-thirds of fields to a human. The deterministic reader supplies exact evidence and the model
supplies a second opinion. Together they reach 100% while still putting four "the model could not confirm this" items in
front of a reviewer. In one experiment, changing a single sentence of the prompt cost the model 5 points: it read PBT from
the wrong row and invented a share count. Both errors were caught, by the evidence check and by the disagreement with the
code reader.

**Honest limits.** There is one gold set, and the deterministic reader's table and regex patterns were written against this
RHP. The Tonbo score therefore proves correctness, not generalisation. The next step is a second hand-labelled RHP, which
needs config only (see [docs/ADDING_AN_IPO.md](docs/ADDING_AN_IPO.md)). Bank policy clause numbers are placeholders, and
the system itself raises that as an exception. CME exposures are entered by a reviewer, because none were supplied.

---

## What a DCM desk gets

| Problem statement asks for | Where it is |
|---|---|
| **Task 1 · Ingestion**: ID, type, version, owner, confidentiality, checksum, timestamp; OCR; time-stamped snapshots | `ipolens/ingest/pdf.py`, `config/sources.yaml`, `data/cases/*/snapshots.yaml` |
| **Task 2 · Extraction with citations**: value, unit, period, file, page, confidence, status; missing flagged, never fabricated | two independent readers `extract/pattern.py` + `extract/llm_reader.py`, merged in `extract/consensus.py`, verified in `validate/evidence.py` |
| **Task 3 · Source hierarchy and exceptions**: never pick silently; reviewer value, reason, source and time recorded | `config/checks.yaml → cross_source`, `review/exceptions.py`, `service.py → decide()` |
| **Task 4 · Calculations and policy**: formula, inputs, lineage; unrounded; division by zero, negative denominators, non-comparable periods; 7 checks + limits with utilisation and headroom; block conclusion when uncertain | `config/metrics.yaml` + `calc/engine.py` (exact Decimal); `config/policy/*.yaml` + `policy/engine.py` |
| **Task 5 · IPO Working + IC note**: configurable templates, Mainboard and SME, facts/calcs/AI labelled, every fact cited, unavailable items marked | `outputs/exports.py`, `narrative/note.py`, `config/ic_note.yaml` |
| **Task 6 · Review, versions, audit**: comment, correct with reason, approve, regenerate without overwriting; audit export; access control and masking | event-sourced versions (`pipeline.py`), hash-chained append-only store (`store/db.py`), RBAC + maker-checker (`security/`, `service.py`) |

**Outputs per version:** IPO Working (.xlsx), IC note (.docx and .pdf), exception report (.csv), audit trail (.csv/.json), lineage (.json), full snapshot (.json).

## What makes it different

1. **Two independent readers, machine four-eyes.** A deterministic code reader (table rows, regexes, typography) and an LLM
   reader extract the same fields. Agreement is evidence. Disagreement locks the field until a person chooses.
2. **Nothing is trusted until it is found on the page.** A value is *verified* only if its excerpt is on the cited page of the
   checksummed document, the value is inside that excerpt, and context checks pass: the table header confirms the period
   columns, the unit marker reads "₹ million", and all mentions in the document agree. A hallucinated number cannot become verified.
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
   human-written recommendation and **maker-checker** (the approver cannot have prepared or reviewed the cycle).
9. **Tamper-evident audit.** Audit and decision tables reject UPDATE and DELETE at the database level, and every event hashes
   its predecessor. A test drops the trigger, edits a row, and shows verification pinpoint the edit.
10. **Bank-grade LLM hygiene.** Locate first, then read: BM25 routing sends about 5 pages, not 554. PII (PAN, Aadhaar, e-mail,
    phone, DIN) is masked before any call. An egress guard sends only `public` documents to external models; restricted
    inputs (policy, CME) never reach any model. The document is treated as untrusted (prompt-injection safe by design). Every
    call is cached by prompt hash for reproducibility. A number guard blocks any AI sentence containing a number that is not
    a verified fact or calculation.

## Quick start

```bash
python -m venv .venv && .venv/Scripts/activate        # Windows (use bin/activate on Linux/macOS)
pip install -r requirements-dev.txt
pytest                                                # 86 tests, about 15 s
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

1. Sign in as **Asha (analyst)**, open *Tonbo Imaging*, choose *Deterministic reader*, press **Run**. A first draft appears in about 3 s: 91/91 verified, 60 metrics, 14/14 tie-outs, conclusion **withheld**.
2. **Exceptions**: the issue-size conflict with its code explanation. Choose the RHP value with a reason. Supply the CME exposure for the ₹50 Cr group cap.
3. Click any page link: the real RHP page renders with the value highlighted, beside the excerpt and every check.
4. Sign in as **Rohan (reviewer)**: record the judgement on the Q1 stub-period loss, acknowledge the unmapped policy clauses, approve the note sections.
5. Sign in as **Meera (approver)**: write the recommendation and approve. Download the Excel Working and the Word note. Open **Audit & versions**: the hash chain is intact, and you can diff v1 against the approved version.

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
tests/             86 tests: accuracy, formulas, edge cases, governance, tamper detection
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
