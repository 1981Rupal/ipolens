# Live runs with Gemini as the second reader (20 Dec 2026)

Mode *Code + LLM, two readers*, on the public demo (https://ipolens-platform.vercel.app, Vercel bom1, Neon Postgres), model
`gemini-2.5-flash`. Each run was scored by the app's own comparison against the case's answer set (`data/cases/<case>/gold.json`),
and every value was also re-compared offline. "Wrong" means a value that differs from the answer set, whatever its review status.

| Case | Code commit | Run time | Mandatory correct | All correct | Wrong | Left for a person |
|---|---|---|---|---|---|---|
| Tonbo (91 values, 56 mandatory) | `cf42c06` | 33.8 s | 98.2% (55/56) | 98.9% (90/91) | 0 | credit rating: readers disagree |
| Tonbo | `671fce4` | 38.3 s | 100% (56/56) | 100% (91/91) | 0 | — |
| Tonbo | `671fce4` | 16.5 s | 98.2% (55/56) | 98.9% (90/91) | 0 | credit rating: readers disagree |
| Encube (86 values, 56 mandatory) | `cf42c06` | 38.3 s | 92.9% (52/56) | 94.2% (81/86) | 0 | 5 cover-page values missing (RHP date, promoter, 3 bid dates) |
| Encube | `671fce4` | 39.9 s | 100% (56/56) | 100% (86/86) | 0 | 30 correct values found by one reader only, in review |
| Encube | `671fce4` | 29.6 s | 100% (56/56) | 100% (86/86) | 0 | 30 correct values found by one reader only, in review |

`671fce4` added cover-page wording variants to the code reader ("BID/ OFFER", capitalised months, "Dated:", "the promoter of our
company is"); the Tonbo harness stayed at 100%.

Gemini is not deterministic: the same document gave 98.2% and 100% on Tonbo. That is why a value from one reader is never verified
on its own, and why a disagreement locks the field for a reviewer instead of being resolved by the machine.

For comparison, an earlier local run on Encube with the on-prem `qwen3.5:4b` (before the code-reader fixes) took "Total current
liabilities" as total liabilities. The balance-sheet tie-out failed in all five periods and sent the figures back for review, so the
error was caught, not published.
