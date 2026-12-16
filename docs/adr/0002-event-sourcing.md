# ADR 0002 · Event-sourced review

**Status:** accepted

**Decision.** The extraction artifact is immutable. Human actions are appended decisions. Each version is `compute(extraction,
config, decisions)`, stored with its sha256.

**Why.** It meets "regenerate without overwriting source data" by construction. It gives free audit, version diffs, exact
reproduction of any past note, and safe concurrent review (one lock per case).

**Consequences.** Recomputation costs about 20–50 ms per decision. Snapshots are stored whole, which uses more storage but keeps
reads simple and fast. Decimal precision had to be pinned explicitly, because thread-local contexts broke reproducibility (found
by a diff, now covered by a test).
