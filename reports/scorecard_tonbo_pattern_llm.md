# Scorecard · Tonbo Imaging India Limited · reader `pattern+llm` · `ollama:qwen3.5:4b`

Measured 2026-12-12T15:39:59+00:00 on document sha256 `85e1fde8bb467bb4…`. Config {"fields": "fields-2026.12.1", "metrics": "metrics-2026.12.1", "checks": "checks-2026.12.1", "policy": "AU-IP-DEMO-2026.1", "sources": "sources-2026.12.1", "icnote": "icnote-2026.12.1"}.

| Measure | Result | Gate |
|---|---|---|
| Field accuracy, critical fields (vs hand-labelled gold) | **100.0%** of 56 | ≥95% ✅ |
| Field accuracy, all gold fields | 100.0% of 91 | |
| Evidence valid, strict (one contiguous excerpt on the cited page, value inside) | 100.0% | 100% ✅ |
| Cited page agrees with gold | 100.0% | |
| Fields verified without human help | 95.6% | |
| Calculation accuracy vs independent exact arithmetic (of metrics computed) | **100.0%** of 13 | 100% ✅ |
| Calculation coverage (key metrics computable from extracted inputs) | 100.0% of 13 | |
| Key metrics equal to values computed from gold inputs (end to end) | 100.0% | |
| Metrics computed | 60/60 | |
| Tie-outs | {'pass': 14, 'fail': 0, 'skipped': 0, 'not_applicable': 0} | |
| IC note sections populated | 100.0% | ≥90% ✅ |
| Machine time to first draft | 2.09 s (+ 197.5 s model time in 6 LLM calls as first measured; this run served 6 from the prompt cache) | |
| Open exceptions for the reviewer | 13 | |

Note: the gold set covers one IPO (Tonbo Imaging). The deterministic reader's patterns were written against this RHP, so its Tonbo score shows correctness, not generalisation. Generalisation is measured by adding a second labelled RHP.
