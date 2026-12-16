# ADR 0001 · Two independent readers instead of one LLM

**Status:** accepted · **Date:** 2026-12-12

**Context.** A single LLM reading an RHP gives plausible but unverifiable values. On Tonbo a local 4B model got 98% of critical
values right, but only a third of its excerpts were verbatim, and a one-sentence prompt change produced two wrong values.

**Decision.** Every field is read by a deterministic code reader (patterns over SEBI-ICDR-mandated sections) and, optionally, by
an LLM. Values are accepted only with page evidence. Agreement raises confidence. Disagreement locks the field for a reviewer.

**Consequences.** It works with no model at all (air-gapped, zero marginal cost). Model errors become visible exceptions instead
of silent mistakes. Patterns need maintenance as new RHP wordings appear: that is config, reviewed like code. The LLM's value is
coverage of unstructured fields and a second opinion, not authority.
