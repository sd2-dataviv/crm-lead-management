"""The model: a self-hosted Ollama server on the local network.

One method matters, `complete()`: a system prompt, a user message and a JSON
Schema in; the parsed JSON object out. Ollama constrains the model's output to
the schema; the caller still validates it, because a schema is a request, not a
proof.

Tests swap the client with `use()`. Nothing here knows about leads.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import settings


class LLMError(Exception):
    """A call that produced nothing usable. The message is safe to show."""


class LLMUnavailable(LLMError):
    """The server could not be reached, timed out or failed. Worth retrying later."""


class LLMBadOutput(LLMError):
    """The model answered, but not with what was asked for. Worth one retry."""


@dataclass
class Completion:
    data: dict
    model: str
    tokens_in: int = 0
    tokens_out: int = 0
    ms: int = 0


class Client(Protocol):
    model: str

    def complete(self, system: str, user: str, schema: dict, *, max_tokens: int = 1500,
                 temperature: float = 0.0, context_tokens: int | None = None) -> Completion: ...

    def status(self) -> dict: ...


class OllamaClient:
    def __init__(self, base_url: str, model: str, *, timeout: float, reasoning: str, context_tokens: int):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.reasoning = reasoning
        self.context_tokens = context_tokens

    def complete(self, system: str, user: str, schema: dict, *, max_tokens: int = 1500,
                 temperature: float = 0.0, context_tokens: int | None = None) -> Completion:
        body = {
            "model": self.model,
            "stream": False,
            "format": schema,
            # gpt-oss reasons before it answers; "low" keeps that short.
            "think": self.reasoning,
            # Temperature 0 for judgements: the same lead should get the same score.
            "options": {"temperature": temperature,
                        "num_ctx": max(self.context_tokens, context_tokens or 0),
                        # Room for the reasoning as well as the answer.
                        "num_predict": max_tokens + 1500},
            "keep_alive": "30m",
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        started = time.perf_counter()
        try:
            res = httpx.post(f"{self.base_url}/api/chat", json=body, timeout=self.timeout)
        except httpx.TimeoutException as exc:
            raise LLMUnavailable(f"The AI model did not answer within {self.timeout:.0f} s.") from exc
        except httpx.HTTPError as exc:
            raise LLMUnavailable("The AI server could not be reached.") from exc
        ms = int((time.perf_counter() - started) * 1000)
        if res.status_code == 404:
            raise LLMUnavailable(f"The AI server does not have the model {self.model}.")
        if res.status_code >= 400:
            raise LLMUnavailable(f"The AI server answered with an error ({res.status_code}).")
        try:
            payload = res.json()
            content = payload["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMBadOutput("The AI server sent a response that could not be read.") from exc
        if payload.get("done_reason") == "length":
            raise LLMBadOutput("The AI ran out of room before finishing its answer.")
        try:
            data = json.loads(content)
        except ValueError as exc:
            raise LLMBadOutput("The AI did not answer in the expected format.") from exc
        if not isinstance(data, dict):
            raise LLMBadOutput("The AI did not answer in the expected format.")
        return Completion(data=data, model=payload.get("model") or self.model,
                          tokens_in=int(payload.get("prompt_eval_count") or 0),
                          tokens_out=int(payload.get("eval_count") or 0), ms=ms)

    def status(self) -> dict:
        """Is the server up, does it have the model, is the model in memory."""
        started = time.perf_counter()
        try:
            tags = httpx.get(f"{self.base_url}/api/tags", timeout=4).json()
            loaded = httpx.get(f"{self.base_url}/api/ps", timeout=4).json()
        except (httpx.HTTPError, ValueError) as exc:
            return {"ok": False, "error": type(exc).__name__, "model": self.model}
        names = {m.get("name") for m in tags.get("models", [])}
        has_model = self.model in names or f"{self.model}:latest" in names
        return {
            "ok": has_model,
            "ms": round((time.perf_counter() - started) * 1000, 1),
            "model": self.model,
            **({} if has_model else {"error": "model not installed on the AI server"}),
            "loaded": any(m.get("name") == self.model for m in loaded.get("models", [])),
        }


class CannedClient:
    """LLM_BASE_URL=fake:// — fixed answers, no server. For browser tests and
    demos on a machine without the model; never for real use."""

    model = "canned"

    def complete(self, system: str, user: str, schema: dict, *, max_tokens: int = 1500,
                 temperature: float = 0.0, context_tokens: int | None = None) -> Completion:
        props = schema.get("properties", {})
        if "score" in props:
            data = {"score": 64, "reason": "Asked about the offer; no budget or timing yet.",
                    "signals": ["asked a question"], "manipulation_attempt": False}
        elif "since_last_contact" in props:
            data = {"summary": "They asked about the offer and are waiting to hear back.",
                    "since_last_contact": "Nothing new since the last contact.",
                    "next_step": "Reply with the details they asked for."}
        elif "body" in props:
            data = {"language": "English", "subject": "Following up",
                    "body": "Hi {first_name}, thanks for your interest. When suits you for a short call? "
                            "{sender_name}"}
        elif "explanation" in props:
            data = {"understood": True, "open_only": True, "status": "", "platform": "", "source": "", "owner": "",
                    "min_score": 60, "search": "", "due": "", "sort": "score", "order": "desc",
                    "explanation": "Open leads scoring 60 or more, best first."}
        elif "fit" in props:
            data = {"fit": 72, "reason": "A business of the kind described; size unclear from its listing.",
                    "industry": "Education", "manipulation_attempt": False}
        else:
            data = {"themes": [], "summary": "No recurring themes yet."}
        return Completion(data=data, model=self.model, ms=1)

    def status(self) -> dict:
        return {"ok": True, "model": self.model, "loaded": True}


_client: Client | None = None
_lock = threading.Lock()


def client() -> Client:
    global _client
    with _lock:
        if _client is None:
            if settings.LLM_BASE_URL.startswith("fake://"):
                _client = CannedClient()
            else:
                _client = OllamaClient(settings.LLM_BASE_URL, settings.LLM_MODEL,
                                       timeout=settings.LLM_TIMEOUT_SECONDS, reasoning=settings.LLM_REASONING,
                                       context_tokens=settings.LLM_CONTEXT_TOKENS)
        return _client


def use(replacement: Client | None) -> None:
    """Swap the client (tests). None goes back to the configured server."""
    global _client
    with _lock:
        _client = replacement


_status_cache: tuple[float, dict] | None = None
STATUS_CACHE_SECONDS = 30


def cached_status() -> dict:
    """status(), at most once per 30 s: health checks and pages ask often."""
    global _status_cache
    now = time.monotonic()
    if _status_cache and _status_cache[0] > now:
        return _status_cache[1]
    result = client().status()
    _status_cache = (now + STATUS_CACHE_SECONDS, result)
    return result


def clear_status_cache() -> None:
    global _status_cache
    _status_cache = None
