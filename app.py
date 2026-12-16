"""Entrypoint for serverless hosts (Vercel). Locally: uvicorn ipolens.api.app:app"""
import os

# config/, data/ and web/ live beside this file, wherever the package itself gets installed
os.environ.setdefault("IPOLENS_ROOT", os.path.dirname(os.path.abspath(__file__)))

from ipolens.api.app import app  # noqa: E402,F401
