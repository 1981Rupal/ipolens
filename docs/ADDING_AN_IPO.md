# Adding an IPO (no code change)

## From the UI

1. **New appraisal → upload the RHP.** IPOLens registers it (sha256, pages, offset), detects the reporting periods from the
   restated P&L header (for example Q1FY27, FY26, FY25, FY24), and writes `var/cases/<id>/case.yaml`.
2. **Run** the deterministic reader. Anything it cannot find is a `missing` exception, never a guess.
3. **Market inputs.** The price band, lot size and other inputs are not in an RHP. Each is a `missing_snapshot` exception: enter
   the value with its source, URL and full retrieval timestamp.
4. **Bank inputs.** The proposed bid and CME exposures are entered by the reviewer, so the group cap and limits stop being `pending`.

## By configuration (repeatable, reviewable)

```
data/cases/<issuer>/
  case.yaml        issuer, board (mainboard|sme), exchanges, policy version, documents, periods, bank_inputs
  rhp.pdf
  snapshots.yaml   approved public snapshots: value, unit, kind, tier, source, url, retrieved_at (with time)
  gold.json        optional: hand-labelled fields for evaluation
```

If a new RHP words something differently, add a pattern to `config/fields.yaml` (a row label, regex or anchor). Every case
benefits, and the change is reviewed like any config change.

## SME issues

- Set `board: sme`. Rules that apply only to Mainboard (for example the ₹2,000 Cr market-cap floor in this policy version)
  report **not applicable**, not fail. That is shown clearly in the note and the Working.
- SME RHPs often present ₹ lakh tables. The unit-marker check flags any table whose marker is not the configured one, so a lakh
  table is never read as million. Add a table definition with `unit_marker: "₹ in lakhs"` and the matching unit.
- Lot sizes are larger and minimum applications higher. Both come from snapshots and are computed (`min_application_inr`).

## A new policy version

Copy `config/policy/AU-IP-DEMO-2026.1.yaml` to a new version, map `bank_clause` for each rule, set `status: approved` and an
effective date, then point `case.yaml → policy` at it. The version and the config hash are stamped on every output.
