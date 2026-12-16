"""IPOLens: evidence-first IPO appraisal. AI reads and writes, code computes and checks, humans decide."""
import os as _os

# Serverless hosts (Vercel) have a read-only code directory: state goes to /tmp, jobs run inline,
# uploads are off and the reference case is appraised on start, so a public demo is always usable.
if _os.environ.get("VERCEL") or _os.environ.get("IPOLENS_PUBLIC_DEMO") == "1":
    for _k, _v in {"IPOLENS_DB_URL": "sqlite:////tmp/ipolens.db", "IPOLENS_CACHE_DIR": "/tmp/ipolens/cache",
                   "IPOLENS_OBJECT_DIR": "/tmp/ipolens/objects", "IPOLENS_UPLOAD_CASES": "/tmp/ipolens/cases",
                   "IPOLENS_LLM_CACHE": "/tmp/ipolens/llm_cache", "IPOLENS_SYNC_JOBS": "1",
                   "IPOLENS_ALLOW_UPLOAD": "0", "IPOLENS_AUTORUN": "pattern", "IPOLENS_PUBLIC_DEMO": "1"}.items():
        _os.environ.setdefault(_k, _v)
