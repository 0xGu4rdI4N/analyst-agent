"""Thin LLM interface so the agents can run against a local Ollama model or a scripted stub."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, List, Optional, Protocol

DEFAULT_MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
DEFAULT_HOST = os.environ.get("OLLAMA_HOST", "http://localhost:11434")


class LLM(Protocol):
    def complete(self, system: str, user: str, max_tokens: int = 1500) -> str: ...


class OllamaLLM:
    """Chat client for a local Ollama server (stdlib only, no API key)."""

    def __init__(self, model: str = DEFAULT_MODEL, host: str = DEFAULT_HOST,
                 num_ctx: int = 8192, timeout_s: float = 300.0):
        self.model = model
        self.url = host.rstrip("/") + "/api/chat"
        self.num_ctx = num_ctx
        self.timeout_s = timeout_s

    def complete(self, system: str, user: str, max_tokens: int = 1500) -> str:
        body = json.dumps({
            "model": self.model, "stream": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "num_ctx": self.num_ctx, "num_predict": max_tokens},
        }).encode()
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
                return json.load(resp)["message"]["content"]
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Could not reach Ollama at {self.url} ({exc.reason}). "
                               f"Is it running, and is '{self.model}' pulled?") from exc


class ScriptedLLM:
    """Returns canned responses in order; records prompts. For tests only."""

    def __init__(self, responses: List[str]):
        self._responses = list(responses)
        self.calls: List[dict] = []

    def complete(self, system: str, user: str, max_tokens: int = 1500) -> str:
        self.calls.append({"system": system, "user": user})
        if not self._responses:
            raise AssertionError("ScriptedLLM ran out of responses")
        return self._responses.pop(0)


_FENCE = re.compile(r"```(?:sql)?\s*(.*?)```", re.S | re.I)


def extract_sql(text: str) -> str:
    m = _FENCE.search(text)
    return (m.group(1) if m else text).strip().rstrip(";").strip()


def extract_json(text: str) -> Optional[Any]:
    """Parse the first JSON object in text (fenced or bare); None if absent or invalid."""
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S | re.I)
    candidate = m.group(1) if m else None
    if candidate is None:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            return None
        candidate = text[start:end + 1]
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        return None
