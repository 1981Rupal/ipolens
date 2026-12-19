# Demo script (about 7 minutes)

**Setup:** `uvicorn ipolens.api.app:app --port 8000` on a fresh database (delete `var/ipolens.db`). Open http://localhost:8000.

| # | Who | Do | Say |
|---|---|---|---|
| 1 | Asha (analyst) | Open *Tonbo Imaging* → reader *Deterministic* → **Run** | "554 pages to a first draft in seconds, about 10 on a laptop. 91 of 91 fields verified against their pages, 60 metrics, 14 of 14 tie-outs. The conclusion is **withheld**: the system knows what it does not know." |
| 2 | | **Extracted fields** → click *RHP p.106* on "Shares offered" | "The real page, value highlighted, excerpt stored, every check listed. Nothing is trusted until it is found on the page." |
| 3 | | **Calculations** → *Issue size* | "Exact decimal on unrounded inputs, formula shown, each input linked to its page. The same formula is a live Excel formula." |
| 4 | | **Exceptions** → issue-size conflict | "₹852.18 Cr vs ₹852.09 Cr. The system will not pick. It explains the gap (14,000 employee shares × ₹65) and asks a person." Choose RHP, type a reason, confirm. "Version 2, logged." |
| 5 | | Supply the group exposure (for example 18.5) and the three limits | "Bank-internal inputs. Until they exist, the checks are *pending*, never pass. Now utilisation and headroom." |
| 6 | Rohan (reviewer) | Exceptions → *Profitable 3 years* → **conditional** with a reason; acknowledge *Policy version uncertain* | "A stub-period loss under a 3-year rule is judgement, so only a reviewer can record it. The policy clauses are unmapped, and the system says so." |
| 7 | | **IC note** → approve each section | "Every line is labelled Fact, Calc, System or AI. An approval binds to the section's fingerprint: change a number and the section re-opens." |
| 8 | Meera (approver) | Write the recommendation → **Approve** | "Only a person writes the recommendation. Maker-checker: anyone who touched this cycle could not approve it." |
| 9 | | **Outputs** → Excel and Word | Excel: named cells, `=offer_shares*price_band_high/CRORE`, parity column. Word: labelled lines with pages. |
| 10 | Internal audit | **Audit & versions** → hash chain intact → diff v1 vs latest | "Append-only and hash-chained. Any version can be rebuilt bit for bit." |

**Optional, on-prem AI:** set `IPOLENS_LLM_PROVIDER=ollama`, run *Code + LLM*, and open **Pipeline**: the routed pages, PII
masked per call, nothing leaves the machine. Then show `reports/scorecard_tonbo_*.md`.

**Questions to expect:** see the "Honest limits" section of the README and [EVALUATION.md](EVALUATION.md).
