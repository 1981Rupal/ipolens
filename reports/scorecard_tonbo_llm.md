# Scorecard · Tonbo Imaging India Limited · reader `llm` · `ollama:qwen3.5:4b`

Measured 2026-12-12T15:39:57+00:00 on document sha256 `85e1fde8bb467bb4…`. Config {"fields": "fields-2026.12.1", "metrics": "metrics-2026.12.1", "checks": "checks-2026.12.1", "policy": "AU-IP-DEMO-2026.1", "sources": "sources-2026.12.1", "icnote": "icnote-2026.12.1"}.

| Measure | Result | Gate |
|---|---|---|
| Field accuracy, critical fields (vs hand-labelled gold) | **98.21%** of 56 | ≥95% ✅ |
| Field accuracy, all gold fields | 90.11% of 91 | |
| Evidence valid, strict (one contiguous excerpt on the cited page, value inside) | 32.97% | 100% ❌ |
| Cited page agrees with gold | 85.71% | |
| Fields verified without human help | 32.97% | |
| Calculation accuracy vs independent exact arithmetic (of metrics computed) | **100.0%** of 10 | 100% ✅ |
| Calculation coverage (key metrics computable from extracted inputs) | 100.0% of 10 | |
| Key metrics equal to values computed from gold inputs (end to end) | 76.92% | |
| Metrics computed | 50/60 | |
| Tie-outs | {'pass': 10, 'fail': 0, 'skipped': 4, 'not_applicable': 0} | |
| IC note sections populated | 100.0% | ≥90% ✅ |
| Machine time to first draft | 2.12 s (+ 197.5 s model time in 6 LLM calls as first measured; this run served 6 from the prompt cache) | |
| Open exceptions for the reviewer | 78 | |

## Not found (flagged to the reviewer, never filled in)

post_offer_shares, lt_borrowings_Q1FY27, lt_borrowings_FY26, lt_borrowings_FY25, peer_pe_paras, peer_pe_data, peer_pe_astra, peer_pe_zen, peer_pe_bharat

Note: the gold set covers one IPO (Tonbo Imaging). The deterministic reader's patterns were written against this RHP, so its Tonbo score shows correctness, not generalisation. Generalisation is measured by adding a second labelled RHP.
