"""LLM adapters: one interface, swappable models.

  gemini         Google Gemini REST (the PoC's model; an external service)
  openai_compat  any OpenAI-compatible endpoint: vLLM / Ollama / LM Studio inside the bank,
                 or a hosted endpoint. Set IPOLENS_LLM_LOCALITY=on_premise for in-perimeter models.
  none           no LLM: the deterministic reader alone

Every call is cached by (model, prompt hash): re-running a case is reproducible and free, and the
cache file is evidence of exactly what the model was asked and what it said.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import time
from pathlib import Path

import httpx

from ...core.config import ROOT

CACHE = Path(os.environ.get("IPOLENS_LLM_CACHE", ROOT / "var" / "llm_cache"))


class LLMError(Exception):
    pass


def _parse_json(txt: str) -> dict:
    txt = re.sub(r"<think>.*?</think>", "", txt, flags=re.S).strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip())
    try:
        return json.loads(txt)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", txt, re.S)
        if m:
            return json.loads(m.group(0))
        raise LLMError("model did not return JSON")


class BaseAdapter:
    provider = "base"
    locality = "external"

    def __init__(self, model: str, timeout: float = 180.0, retries: int = 3):
        self.model, self.timeout, self.retries = model, timeout, retries
        self.calls: list[dict] = []

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    def _raw(self, system: str, user: str) -> str:  # pragma: no cover - implemented by subclasses
        raise NotImplementedError

    def complete_json(self, system: str, user: str, *, purpose: str = "") -> dict:
        key = hashlib.sha256((self.name + "\x00" + system + "\x00" + user).encode()).hexdigest()
        path = CACHE / f"{key}.json"
        if path.exists():
            rec = json.loads(path.read_text(encoding="utf-8"))
            self.calls.append({"purpose": purpose, "prompt_sha256": key, "cached": True, "ms": rec.get("ms", 0), "first_run_at": rec.get("at")})
            return rec["response"]
        t0 = time.time()
        last = None
        for attempt in range(self.retries):
            try:
                txt = self._raw(system, user)
                resp = _parse_json(txt)
                break
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = e
            except LLMError as e:
                last = e
                if "context" in str(e).lower() or "HTTP 4" in str(e):
                    raise
            time.sleep(min(2 ** attempt * 2, 20))
        else:
            raise LLMError(f"{self.name} failed after {self.retries} attempts: {last}")
        ms = int((time.time() - t0) * 1000)
        CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"model": self.name, "purpose": purpose, "at": dt.datetime.now(dt.timezone.utc).isoformat(),
                                    "system": system, "user": user, "response": resp, "ms": ms}, ensure_ascii=False), encoding="utf-8")
        self.calls.append({"purpose": purpose, "prompt_sha256": key, "cached": False, "ms": ms})
        return resp


class GeminiAdapter(BaseAdapter):
    provider = "gemini"
    locality = "external"

    def __init__(self, model: str, api_key: str, **kw):
        super().__init__(model, **kw)
        if not api_key:
            raise LLMError("GEMINI_API_KEY is not set")
        self._key = api_key

    def _raw(self, system: str, user: str) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": user}]}],
                "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
        r = httpx.post(url, params={"key": self._key}, json=body, timeout=self.timeout)
        if r.status_code == 429 or r.status_code >= 500:
            raise httpx.TransportError(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise LLMError(f"Gemini HTTP {r.status_code}: {r.text[:200]}")
        j = r.json()
        parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts")) or []
        return "".join(p.get("text", "") for p in parts)


class OpenAICompatAdapter(BaseAdapter):
    provider = "openai_compat"

    def __init__(self, model: str, base_url: str, api_key: str = "", locality: str = "on_premise", **kw):
        super().__init__(model, **kw)
        self.base_url = base_url.rstrip("/")
        self._key = api_key
        self.locality = locality

    def _raw(self, system: str, user: str) -> str:
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        body = {"model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self.timeout)
        if r.status_code == 429 or r.status_code >= 500:
            raise httpx.TransportError(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise LLMError(f"HTTP {r.status_code}: {r.text[:200]}")
        return r.json()["choices"][0]["message"]["content"] or ""


class OllamaAdapter(BaseAdapter):
    """Native Ollama API: lets us set the context window (the OpenAI-compatible endpoint cannot),
    disable 'thinking' output, and force JSON. For a bank, Ollama or vLLM runs inside the perimeter."""
    provider = "ollama"
    locality = "on_premise"

    def __init__(self, model: str, base_url: str = "http://localhost:11434", num_ctx: int = 16384, **kw):
        super().__init__(model, **kw)
        self.base_url = base_url.rstrip("/").removesuffix("/v1")
        self.num_ctx = num_ctx

    def _raw(self, system: str, user: str) -> str:
        body = {"model": self.model, "stream": False, "format": "json", "think": False,
                "options": {"temperature": 0, "num_ctx": self.num_ctx},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        r = httpx.post(f"{self.base_url}/api/chat", json=body, timeout=self.timeout)
        if r.status_code >= 500:
            raise httpx.TransportError(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise LLMError(f"HTTP {r.status_code}: {r.text[:200]}")
        return r.json().get("message", {}).get("content", "")


def adapter_from_env(provider: str | None = None) -> BaseAdapter | None:
    """Build the configured adapter. Secrets come only from the environment / a secret store."""
    provider = (provider or os.environ.get("IPOLENS_LLM_PROVIDER", "none")).lower()
    if provider in ("", "none", "off"):
        return None
    if provider == "gemini":
        return GeminiAdapter(os.environ.get("IPOLENS_LLM_MODEL", "gemini-2.5-flash"), os.environ.get("GEMINI_API_KEY", ""))
    if provider == "ollama":
        return OllamaAdapter(os.environ.get("IPOLENS_LLM_MODEL", "qwen3.5:4b"),
                             os.environ.get("IPOLENS_LLM_BASE_URL", "http://localhost:11434"),
                             num_ctx=int(os.environ.get("IPOLENS_LLM_NUM_CTX", "16384")),
                             timeout=float(os.environ.get("IPOLENS_LLM_TIMEOUT", "900")))
    if provider in ("openai_compat", "vllm"):
        return OpenAICompatAdapter(
            os.environ.get("IPOLENS_LLM_MODEL", "qwen3.5:4b"),
            os.environ.get("IPOLENS_LLM_BASE_URL", "http://localhost:11434/v1"),
            os.environ.get("IPOLENS_LLM_API_KEY", ""),
            locality=os.environ.get("IPOLENS_LLM_LOCALITY", "on_premise"),
            timeout=float(os.environ.get("IPOLENS_LLM_TIMEOUT", "600")))
    raise LLMError(f"unknown LLM provider '{provider}'")
