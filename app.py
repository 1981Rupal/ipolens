"""Entrypoint for serverless hosts (Vercel). Locally: uvicorn ipolens.api.app:app"""
from ipolens.api.app import app  # noqa: F401
