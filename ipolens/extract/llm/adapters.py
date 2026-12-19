"""LLM adapters: one interface, swappable models.

  gemini         Google Gemini REST (the PoC's model; an external service)
  openai_compat  any OpenAI-compatible endpoint: vLLM / Ollama / LM Studio inside the bank,
                 or a hosted endpoint. Set IPOLENS_LLM_LOCALITY=on_premise for in-perimeter models.
  replay         recorded answers of an earlier run, served by prompt hash from data/cases/*/llm_replay/
                 (never calls a network: reproduces a published scorecard without the model)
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

from ...core.config import CASES_DIR, ROOT

CACHE = Path(os.environ.get("IPOLENS_LLM_CACHE", ROOT / "var" / "llm_cache"))


class LLMError(Exception):
    pass


class LLMUnreachable(LLMError):
    """The model endpoint refused the connection: fail fast instead of retrying every group."""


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
    max_concurrency = 4          # parallel calls the endpoint handles well (a local Ollama serialises anyway)

    def __init__(self, model: str, timeout: float = 180.0, retries: int = 3):
        self.model, self.timeout, self.retries = model, timeout, retries
        self.calls: list[dict] = []
        self.deadline: float | None = None      # absolute time.time(); no new attempt starts after it
        self.unreachable: str | None = None

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"

    @property
    def cache_name(self) -> str:
        """The model identity that goes into the prompt hash."""
        return self.name

    def _timeout(self) -> float:
        if self.deadline is None:
            return self.timeout
        return max(1.0, min(self.timeout, self.deadline - time.time()))

    def _raw(self, system: str, user: str) -> str:  # pragma: no cover - implemented by subclasses
        raise NotImplementedError

    def complete_json(self, system: str, user: str, *, purpose: str = "") -> dict:
        key = prompt_key(self.cache_name, system, user)
        path = CACHE / f"{key}.json"
        if path.exists():
            rec = json.loads(path.read_text(encoding="utf-8"))
            self.calls.append({"purpose": purpose, "prompt_sha256": key, "cached": True, "ms": rec.get("ms", 0), "first_run_at": rec.get("at")})
            return rec["response"]
        if self.unreachable:
            raise LLMUnreachable(self.unreachable)
        t0 = time.time()
        last = None
        for attempt in range(self.retries):
            if self.deadline is not None and time.time() >= self.deadline:
                raise LLMError(f"{self.name}: time budget exhausted before the call ({purpose})")
            try:
                txt = self._raw(system, user)
                resp = _parse_json(txt)
                break
            except httpx.ConnectError as e:
                self.unreachable = f"{self.name} unreachable: {e}"
                raise LLMUnreachable(self.unreachable) from None
            except (httpx.TimeoutException, httpx.TransportError) as e:
                last = e
            except LLMError as e:
                last = e
                if "context" in str(e).lower() or "HTTP 4" in str(e):
                    raise
            pause = min(2 ** attempt * 2, 20)
            if self.deadline is not None and time.time() + pause >= self.deadline:
                raise LLMError(f"{self.name}: time budget exhausted after {attempt + 1} attempt(s): {last}")
            time.sleep(pause)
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
        r = httpx.post(url, params={"key": self._key}, json=body, timeout=self._timeout())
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
        r = httpx.post(f"{self.base_url}/chat/completions", json=body, headers=headers, timeout=self._timeout())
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
    max_concurrency = 1          # one local model: parallel requests only queue inside Ollama

    def __init__(self, model: str, base_url: str = "http://localhost:11434", num_ctx: int = 16384, **kw):
        super().__init__(model, **kw)
        self.base_url = base_url.rstrip("/").removesuffix("/v1")
        self.num_ctx = num_ctx

    def _raw(self, system: str, user: str) -> str:
        body = {"model": self.model, "stream": False, "format": "json", "think": False,
                "options": {"temperature": 0, "num_ctx": self.num_ctx},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        r = httpx.post(f"{self.base_url}/api/chat", json=body, timeout=self._timeout())
        if r.status_code >= 500:
            raise httpx.TransportError(f"HTTP {r.status_code}")
        if r.status_code >= 400:
            raise LLMError(f"HTTP {r.status_code}: {r.text[:200]}")
        return r.json().get("message", {}).get("content", "")


def prompt_key(model_name: str, system: str, user: str) -> str:
    return hashlib.sha256((model_name + "\x00" + system + "\x00" + user).encode()).hexdigest()


class ReplayAdapter(BaseAdapter):
    """Serves recorded model answers by prompt hash. It never opens a network connection.

    Recordings are prompt-cache entries ({model, purpose, at, system, user, response, ms}) committed under
    data/cases/<case>/llm_replay/. The prompt hash includes the recorded model's name, so a recording
    only answers the exact prompt the real model was asked. A prompt that was never recorded raises
    LLMError, which the reader and the note treat as a degraded LLM run (never as an empty answer)."""
    provider = "replay"
    locality = "on_premise"
    max_concurrency = 4

    def __init__(self, dirs: list[Path] | None = None, **kw):
        super().__init__("replay", **kw)
        dirs = dirs if dirs is not None else sorted(CASES_DIR.glob("*/llm_replay"))
        self.entries: dict[str, dict] = {}
        for d in dirs:
            for p in sorted(Path(d).glob("*.json")):
                if p.name.startswith("_"):
                    continue
                rec = json.loads(p.read_text(encoding="utf-8"))
                self.entries[p.stem] = rec
        models = sorted({e.get("model", "") for e in self.entries.values()})
        if not self.entries:
            raise LLMError("replay: no recorded answers found (expected data/cases/<case>/llm_replay/*.json)")
        if len(models) > 1:
            raise LLMError(f"replay: recordings come from more than one model: {models}")
        self.recorded_model = models[0]
        self.recorded_at = min((e.get("at") or "")[:10] for e in self.entries.values())

    @property
    def name(self) -> str:
        return f"replay of {self.recorded_model} recorded {self.recorded_at}"

    @property
    def cache_name(self) -> str:
        return self.recorded_model

    def complete_json(self, system: str, user: str, *, purpose: str = "") -> dict:
        key = prompt_key(self.recorded_model, system, user)
        rec = self.entries.get(key)
        if rec is None:
            raise LLMError(f"replay: no recorded answer for this prompt ({purpose}, sha256 {key[:12]}…): "
                           "the document, configuration or prompt changed since the recording")
        self.calls.append({"purpose": purpose, "prompt_sha256": key, "cached": True, "replayed": True,
                           "ms": rec.get("ms", 0), "first_run_at": rec.get("at")})
        return rec["response"]


def adapter_from_env(provider: str | None = None) -> BaseAdapter | None:
    """Build the configured adapter. Secrets come only from the environment / a secret store."""
    provider = (provider or os.environ.get("IPOLENS_LLM_PROVIDER", "none")).lower()
    if provider in ("", "none", "off"):
        return None
    if provider == "replay":
        d = os.environ.get("IPOLENS_LLM_REPLAY_DIR")
        return ReplayAdapter([Path(x) for x in d.split(os.pathsep)] if d else None)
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
