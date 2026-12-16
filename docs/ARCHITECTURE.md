# Architecture

**Rule of the system:** AI reads and writes. Code computes and checks. Humans decide. Every number traces to its page.

```
                ┌─────────────────────────────── inside the bank perimeter (RBAC · masking · audited) ───────────────────────────────┐
 Sources        │  M1 Ingest            M2 Read (two readers)       M3 Validate          M4 Calculate        M5 Policy         M6 Draft    │  M7 Review
 RHP PDF ──────►│  checksum, metadata   pattern reader (code)  ┐    excerpt on page      60 metrics, exact   7 checks +        Excel,       │  exceptions,
 snapshots ────►│  page text + labels   LLM reader (routed,    ├──► value in excerpt ──► tie-outs (14)   ──► 3 limits,     ─► Word/PDF  ──►│  decisions with
 policy YAML ──►│  OCR (Tesseract)      masked, cached)        ┘    header/unit/mentions cross-source        6 outcomes,       note, CSV,   │  reasons, section
 CME inputs ───►│  BM25 router          consensus → lock on        confidence score     signals             conclusion gate   lineage      │  + final approval
                │                       disagreement                                                                                       │
                │   config registry (versioned YAML, hashed)        evidence store (append-only, hash-chained, content-addressed files)     │
                └────────────────────────────────────────────── corrections are appended decisions → new version ◄─────────────────────────┘
```

## Modules

| Module | Code | Responsibility | AI? |
|---|---|---|---|
| M1 Ingest | `ingest/pdf.py`, `router.py`, `periods.py`, `outline.py` | Register the document (sha256, type, tier, version date, owner, confidentiality, time). Read text per page. Map PDF pages to printed RHP pages, per page and with a dominant offset; pages whose own label disagrees are cited by PDF page, never guessed. Send image-only pages to OCR. Detect reporting periods from the restated P&L header. Read headings from typography. BM25 routing. | No |
| M2 Read | `extract/pattern.py`, `llm_reader.py`, `consensus.py` | Reader A (code): table rows by label and column, with a header-period check and unit-marker check; regexes on anchored pages with mentions-agree; peer table discovery. Reader B (LLM): routed pages only, strict JSON schema, PII masked, egress-guarded, cached. Consensus: agree → one value; one reader only → flagged; disagree → locked. | Reader B |
| M3 Validate | `validate/evidence.py` | Per-field checks and a transparent confidence score; snapshot freshness and timestamp precision. | No |
| M4 Calculate | `calc/expr.py`, `calc/engine.py` | Safe formula language (AST whitelist, exact Decimal, pinned context). Metric DAG with guards. Tie-outs, cross-source checks with explainers, engine signals. Excel transpiler. | No |
| M5 Policy | `policy/engine.py` | Typed rule handlers from versioned YAML; limits with utilisation and headroom; policy-version uncertainty; conclusion gate. | No |
| M6 Draft | `narrative/note.py`, `guard.py`, `outputs/exports.py` | IC note as data (labelled lines + tables, fingerprinted sections); optional AI paragraphs behind the number guard; Excel/Word/PDF/CSV/JSON renderers. | Optional |
| M7 Review | `review/exceptions.py`, `service.py`, `api/app.py`, `web/` | Exception queue with typed, narrow actions; reasons required; judgement calls reserved for reviewers; section approvals; maker-checker final approval; versions and diffs. | No |

## Data model (output objects required by the problem statement)

| Object | Fields carried |
|---|---|
| Extracted Field Record | key, label, value, unit, period, source file (doc_id + sha256), pdf_page, rhp_page, excerpt, reader(s), agreement, checks[], score, confidence, status (verified / review / missing / conflict / accepted / corrected / not_applicable), original value if corrected |
| Calculated Metric Record | id, label, formula, expanded formula, inputs[] (with kind, value, unit, period, page/source, verified), depends_on, value (exact), display value, period, unit, status (ok / provisional / flagged / blocked / not_meaningful / division_by_zero / non_comparable / unit_mismatch / reviewer_override), flags |
| Compliance Test Record | rule id, label, policy clause reference, bank clause, threshold, actual, status, detail, inputs, reviewer note, system status before review |
| IC Note Section | id, title, lines[] (kind fact/calc/system/ai/human, text, refs with page or snapshot), tables[], fingerprint, approval state |
| Audit Event | seq, time, actor, role, action, target, before, after, reason, version, prev_hash, hash |

## Event sourcing and versions

```
extraction (immutable, sha256) ─┐
config registry (hashed) ───────┼──► compute() ──► version N snapshot (sha256)
decisions 1..k (append-only) ───┘
```

- A reviewer never edits data. They append a decision such as `{exception, action, value, reason, actor, role, time}`.
- `compute()` is a pure function, so version N can be rebuilt bit for bit from the same three inputs. Decimal precision is
  pinned explicitly because Python's decimal context is thread-local. A test recomputes on a fresh thread and compares hashes.
- A version diff shows which fields, metrics, policy outcomes, exceptions and note sections changed. Every change is explained by
  the decisions between the two versions.
- A new extraction (for example a re-filed RHP) starts a new review cycle. Earlier decisions stay in the audit trail but are not
  carried over silently.

## Lineage

`metric → inputs → fields → (document sha256, PDF page, printed page, excerpt)` is stored in every metric record. It appears in
the UI (click any input chip), the Excel "Lineage" sheet and `lineage.json`. IC note sections declare their dependencies in
`config/ic_note.yaml`, and their fingerprints make approval invalidation automatic.

## Why these choices

See [adr/](adr/). In short: two readers beat one model, event sourcing makes audit and regeneration free, policy as code makes
the bank's rules reviewable by Compliance, and a self-hosted model keeps documents inside the perimeter.
