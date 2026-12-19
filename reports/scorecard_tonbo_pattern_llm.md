# Scorecard · Tonbo Imaging India Limited · reader `pattern+llm` · `ollama:qwen3.5:4b`

Measured 2026-12-19T18:08:04+00:00 on document sha256 `85e1fde8bb467bb4…`. Config {"fields": "fields-2026.12.2", "metrics": "metrics-2026.12.1", "checks": "checks-2026.12.2", "policy": "AU-IP-DEMO-2026.1", "sources": "sources-2026.12.2", "icnote": "icnote-2026.12.1"}.

| Measure | Result | Gate |
|---|---|---|
| Field accuracy, critical fields (vs hand-labelled gold) | **98.21%** of 56 | ≥95% ✅ |
| Field accuracy, all gold fields | 98.9% of 91 | |
| Evidence valid, strict (one contiguous excerpt on the cited page, value inside) | 98.9% | 100% ❌ |
| Cited page agrees with gold | 100.0% | |
| Fields verified without human help | 94.51% | |
| Calculation accuracy vs independent exact arithmetic (of metrics computed) | **100.0%** of 13 | 100% ✅ |
| Calculation coverage (key metrics computable from extracted inputs) | 100.0% of 13 | |
| Key metrics equal to values computed from gold inputs (end to end) | 100.0% | |
| Metrics computed | 60/60 | |
| Tie-outs | {'pass': 14, 'fail': 0, 'skipped': 0, 'not_applicable': 0} | |
| IC note sections populated | 100.0% | ≥90% ✅ |
| Machine time to first draft (extraction + compute, document already ingested) | 141.71 s (+ 139.5 s model time in 6 LLM calls as first measured; this run served 0 from the prompt cache) | |
| End to end including PDF ingestion (0.1 s) | 141.81 s | |
| Open exceptions for the reviewer | 15 | |
| LLM status | ok | |

## Not found (flagged to the reviewer, never filled in)

credit_rating

Note: the gold set covers one IPO (Tonbo Imaging). The deterministic reader's patterns were written against this RHP, so its Tonbo score shows correctness, not generalisation. Generalisation is measured by adding a second labelled RHP.
