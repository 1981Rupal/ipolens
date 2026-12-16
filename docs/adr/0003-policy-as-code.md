# ADR 0003 · Investment Policy as versioned configuration

**Decision.** Rules are typed handlers (rating floor, metric threshold, profit track, holding cap, exposure cap, stop-loss,
limits) configured in a YAML file that carries a version, status, effective dates and clause references. There are six
outcomes plus not-applicable. A missing input is pending.

**Why.** Compliance can read and approve the rules without reading Python. A policy change is a new file, not a deployment.
Every output states which version it used. An unapproved or unmapped version withholds any conclusion (Task 4).

**Consequences.** New rule *types* need code. New thresholds, rules of existing types, applicability (Mainboard/SME) and limits do not.
