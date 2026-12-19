# Evaluation

The problem statement's acceptance indicators are measured, not asserted.

```bash
python -m ipolens.eval.harness --case tonbo --reader pattern
IPOLENS_LLM_PROVIDER=ollama IPOLENS_LLM_MODEL=qwen3.5:4b python -m ipolens.eval.harness --case tonbo --reader llm
IPOLENS_LLM_PROVIDER=ollama IPOLENS_LLM_MODEL=qwen3.5:4b python -m ipolens.eval.harness --case tonbo --reader pattern+llm
```

## Method

- **Ground truth**: `data/cases/tonbo/gold.json`, which holds 91 fields (56 critical) hand-labelled from the RHP with PDF page and verbatim excerpt.
- **Extraction accuracy**: a field is correct if its value equals gold. Numbers must match within 0.005 after unit
  normalisation, dates must be the same ISO date, and text must match on its first significant characters. Page agreement with gold is reported separately.
- **Evidence validity (traceability)**: the stored excerpt is found verbatim on the cited page of the registered document *and*
  the value is inside it. This is checked against the PDF, not against gold.
- **Calculation accuracy**: 13 key metrics are recomputed outside the engine with Python `Fraction` (exact rational arithmetic)
  from the *same inputs the engine used*. This tests formula correctness, the problem statement's "100% for formula-driven
  calculations". A separate end-to-end figure recomputes the same metrics from *gold* inputs. The unit tests check a further
  23 metrics against hand-written expected values, including the strict 1% boundary (5,72,820 shares).
- **Output completeness**: the share of non-human IC-note sections with content.
- **Productivity**: machine time to first draft. The *Cycle time* panel (Audit & versions) records, from the audit trail, the time from run to last exception resolved, to sections approved, to final approval, per role, with the number of human actions; a timed pilot uses it. The "≥60% faster" gate is measured there, not claimed here.

## Results (re-run 19 Dec 2026 after the review-panel fixes, Tonbo RHP, 554 pages)

| | Code reader (default) | LLM only (`qwen3.5:4b`, on-prem) | Code + LLM |
|---|---|---|---|
| Critical field accuracy | 100% (56/56) | 96.43% (54/56) | 98.21% (55/56; 1 disagreement left to the reviewer) |
| All-field accuracy | 100% (91/91) | 89.01% | 98.9% |
| Evidence valid, strict | 100% | 29.67% | 98.9% |
| Page agrees with gold | 100% | 85.71% | 100% |
| Verified without human touch | 100% | 29.67% | 94.51% |
| Formula accuracy | 100% (13/13) | 100% (10/10 computable) | 100% |
| End-to-end metric accuracy | 100% | 76.92% | 100% |
| Tie-outs | 14 pass | 11 pass, 3 skipped | 14 pass |
| Note sections populated | 100% | 100% | 100% |
| Time to first draft | 2.3 s | + 139.5 s model (6 calls) | 2.2 s + 139.5 s model |
| Open exceptions for the reviewer | 9 | 81 | 15 |

The LLM-only misses were mostly nulls (post-offer shares, long-term borrowings shown as "–", and peer P/Es it was not asked for); one was
the credit-rating wording. In consensus mode that disagreement is not resolved by the machine: the field is left for the reviewer, which
is why consensus scores 98.2% rather than 100%. The model's answers are recorded in `data/cases/tonbo/llm_replay/`, and replaying them
reproduces these numbers exactly (`--provider replay`).

## Findings worth knowing

1. **Small models read well but quote badly.** The 4B model stitched excerpts together (column header + cell), so only a third
   were verbatim. IPOLens accepts a stitched excerpt only as a weaker tier: every fragment must be verbatim on the page and in
   page order, confidence is capped at medium, and the field still goes to review.
2. **Prompt wording is a model-risk variable.** Asking for "one contiguous excerpt" dropped critical accuracy to 92.86%. The
   model read PBT from the "before exceptional items" row (1,000.41 vs 992.65) and returned 7,40,00,000 post-offer shares. Both
   were caught, by the evidence check, the code reader and the tie-outs. The wording was reverted. Prompts are therefore part of
   the versioned configuration that model validation should cover.
3. **The RHP is internally consistent, and IPOLens proves it**: all 14 tie-outs pass. These include the mean of the five peer
   P/Es = 81.62× as stated, computed return on average equity 9.754% vs RoNW 9.75% disclosed, and the anchor filing implying ₹699.9975 per share.

## What is not yet proven

- **Generalisation.** One gold set. The code reader's patterns were written against this RHP. To prove it generalises, add a
  second RHP with a gold file (about 40 critical fields, half a day to label) and run the harness. Only config should change.
- **Productivity.** Needs the pilot.
- **PostgreSQL and OCR in the container.** Implemented, not run here (no Docker daemon or Tesseract on the build machine).
