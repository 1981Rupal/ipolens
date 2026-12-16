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
- **Productivity**: machine time to first draft. Reviewer time is captured in the audit trail (first view to approval) during the pilot. The "≥60% faster" gate is measured there, not claimed here.

## Results (12 Dec 2026, Tonbo RHP, 554 pages)

| | Code reader | LLM only (`qwen3.5:4b`, on-prem) | Code + LLM |
|---|---|---|---|
| Critical field accuracy | 100% (56/56) | 98.21% (55/56) | 100% |
| All-field accuracy | 100% (91/91) | 90.11% | 100% |
| Evidence valid, strict | 100% | 32.97% | 100% |
| Page agrees with gold | 100% | 85.71% | 100% |
| Verified without human touch | 100% | 32.97% | 95.6% |
| Formula accuracy | 100% (13/13) | 100% (10/10 computable) | 100% |
| End-to-end metric accuracy | 100% | 76.92% | 100% |
| Tie-outs | 14 pass | 10 pass, 4 skipped | 14 pass |
| Note sections populated | 100% | 100% | 100% |
| Time to first draft | 2.1 s | 2.1 s + 197.5 s model | 2.1 s + 197.5 s model |
| Open exceptions for the reviewer | 9 | 78 | 13 |

The LLM-only misses were nulls (post-offer shares, long-term borrowings shown as "–", and peer P/Es it was not asked for). None
were wrong values. The extra exceptions in consensus mode are exactly the fields the model could not confirm.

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
