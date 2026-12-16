import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("IPOLENS_SECRET", "test-secret")


@pytest.fixture(scope="session")
def reg():
    from ipolens.core.config import load_registry
    return load_registry("tonbo")


@pytest.fixture(scope="session")
def doc(reg):
    from ipolens.ingest.pdf import ingest_pdf
    return ingest_pdf(reg.case_dir / "rhp.pdf", doc_id="rhp")


@pytest.fixture(scope="session")
def extraction(reg, doc):
    from ipolens.pipeline import extract
    return extract(reg, doc, "pattern")


@pytest.fixture(scope="session")
def snap(reg, doc, extraction):
    from ipolens.pipeline import compute
    return compute(reg, doc, extraction, [])


@pytest.fixture(scope="session")
def gold(reg):
    import json
    return {g["key"]: g for g in json.loads((reg.case_dir / "gold.json").read_text(encoding="utf-8"))}
