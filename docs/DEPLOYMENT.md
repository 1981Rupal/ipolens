# Deployment

IPOLens is one stateless application image plus a database and a file store. The LLM is optional and always swappable.

## Topologies

| Stage | Setup | Notes |
|---|---|---|
| Laptop / demo | `uvicorn ipolens.api.app:app` with SQLite and local files | No internet needed. Deterministic reader only, or a local Ollama model |
| Public demo | Vercel serverless (`app.py`, `vercel.json`): https://ipolens-platform.vercel.app | `VERCEL=1` switches state to `/tmp`, runs jobs inline, appraises the reference case on start and disables uploads. State is per instance and not durable: demo only |
| Pilot (DCM desk) | `docker compose up` (app + PostgreSQL); `--profile onprem-llm` adds an Ollama model server | One VM in the bank DC; run beside the manual process for live IPOs |
| Production | Bank Kubernetes/OpenShift: 2+ app replicas, managed PostgreSQL, shared object store (PVC or S3-compatible on prem), vLLM on a GPU node, IdP in front (OIDC) | `deploy/k8s/ipolens.yaml`: non-root, read-only filesystem, default-deny egress |
| Air-gapped | Same as production; the image already contains the UI assets (no CDN) and Tesseract; models are loaded from an internal registry | Gemini (external) is disabled by configuration |

## Configuration

All settings are environment variables (see `.env.example`). Secrets come from the bank's vault.

| Variable | Purpose |
|---|---|
| `IPOLENS_ENV=production` | Disables demo users |
| `IPOLENS_SECRET` | Token signing key (≥ 32 random bytes) |
| `IPOLENS_DB_URL` | `postgresql+psycopg://…` in production |
| `IPOLENS_LLM_PROVIDER` | `none`, `ollama`, `vllm`/`openai_compat`, `gemini` |
| `IPOLENS_LLM_LOCALITY` | `on_premise` or `external` (controls which documents may be sent) |
| `IPOLENS_LLM_NUM_CTX` | Context window for Ollama (16384 measured to fit the routed pages) |

## Sizing the on-prem model

Measured on a laptop: `qwen3.5:4b` read 86 fields in 6 calls, with about 140 s of model time and no GPU tuning. For a desk
appraising a few IPOs a week, a single mid-range GPU running vLLM with a 7–14B instruction model is ample. Because the
deterministic reader produces the first draft in about 2 s, the model is the second reader and never the critical path.
Re-runs are served from the prompt cache.

## Scaling

- **More IPOs**: the API is stateless, so add replicas. Extraction jobs move to a queue (RQ/Celery) with N workers. PDF page
  text is cached by document hash.
- **More documents per IPO** (anchor file, NSE filings, policy extract): each is registered with its own tier and
  confidentiality, and its readers are added in config.
- **More policies or products**: a new policy YAML version, selected per case. Nothing is redeployed.
- **Database growth**: version snapshots are JSON (about 200–400 KB each). Partition by case or year, and archive approved cases to cold storage with their hashes.

## Operations

- `GET /api/health` reports the DB dialect, OCR engine and LLM configuration (used by probes).
- `GET /api/audit/verify` checks the hash chain. Schedule it nightly and alert on failure.
- Backups: PostgreSQL PITR plus the object store. A case can always be rebuilt from its extraction, config hash and decisions.
- Upgrades: config files carry versions and the config hash is stamped on every output. Code upgrades do not change past versions, which are stored snapshots.
