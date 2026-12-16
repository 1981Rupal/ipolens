# ADR 0004 · Self-hosted model by default; external models behind an egress guard

**Decision.** One adapter interface supports Ollama, vLLM and other OpenAI-compatible servers, and Gemini. Default locality is
on-premise. Document confidentiality decides what may be sent (`config/sources.yaml → llm_egress`). PII is masked, and calls are
cached by prompt hash.

**Why.** A bank's internal documents (policy extract, CME exposures) must not leave the perimeter, and the vendor of a model
must be swappable without code changes. A 4B model on a laptop already gives useful second-reader coverage (measured).

**Consequences.** On-prem GPU capacity is needed for speed. External models remain possible for public RHP text only, if the bank approves it.
