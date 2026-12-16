# IPOLens API + reviewer UI. One image; stateless; scale horizontally behind the bank's load balancer.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    IPOLENS_ROOT=/app TESSDATA_PREFIX=/usr/share/tesseract-ocr/5/tessdata
# Tesseract gives PyMuPDF its OCR engine for scanned pages (policy extract, price-band adverts)
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY ipolens ./ipolens
COPY config ./config
COPY web ./web
COPY data ./data
RUN useradd --uid 10001 --create-home ipolens && mkdir -p /app/var && chown -R ipolens /app/var
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -fsS http://localhost:8000/api/health || exit 1
CMD ["uvicorn", "ipolens.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--workers", "2"]
