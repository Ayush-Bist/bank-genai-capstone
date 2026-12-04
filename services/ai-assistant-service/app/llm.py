"""Azure OpenAI wrapper (chat completions + embeddings).

LLM fundamentals implemented here:
  * every call logs prompt / completion / total tokens read from the API `usage` field
  * temperature, top_p and max_tokens are always passed explicitly (configurable per task)
  * a pre-flight token estimate guards the model context window
Robustness (Prompt Engineering & Model APIs):
  * 429 rate limit  -> retry with exponential back-off + jitter, honouring Retry-After
  * timeout / connection error / 5xx -> retry with back-off
  * content filter (prompt or completion) -> no retry, raised as ContentFilteredError
"""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import openai
import tiktoken

from app.common import log_event
from app.config import Settings

try:
    _ENC = tiktoken.get_encoding("o200k_base")  # gpt-4o / gpt-4.1 family tokenizer
except Exception:  # pragma: no cover - offline fallback
    _ENC = None


def count_tokens(text: str) -> int:
    if _ENC is None:
        return max(1, len(text) // 4)
    return len(_ENC.encode(text))


def count_message_tokens(messages: list[dict]) -> int:
    # ~4 tokens of overhead per message for role/formatting (OpenAI cookbook approximation)
    total = 3
    for m in messages:
        total += 4 + count_tokens(str(m.get("content") or "")) + count_tokens(str(m.get("tool_calls") or ""))
    return total


class LLMError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class ContentFilteredError(LLMError):
    def __init__(self, where: str, detail: str = ""):
        super().__init__(400, "CONTENT_FILTERED", f"Azure OpenAI content filter blocked the {where}")
        self.where = where
        self.detail = detail


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    embedding_tokens: int = 0
    llm_calls: int = 0

    def add_chat(self, u) -> None:
        if u is None:
            return
        self.prompt_tokens += u.prompt_tokens or 0
        self.completion_tokens += u.completion_tokens or 0
        self.total_tokens += u.total_tokens or 0
        self.llm_calls += 1

    def cost_usd(self, s: Settings) -> float:
        return round(self.prompt_tokens / 1e6 * s.price_input_per_1m
                     + self.completion_tokens / 1e6 * s.price_output_per_1m
                     + self.embedding_tokens / 1e6 * s.price_embedding_per_1m, 8)

    def as_dict(self, s: Settings) -> dict:
        return {"prompt_tokens": self.prompt_tokens, "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens, "embedding_tokens": self.embedding_tokens,
                "llm_calls": self.llm_calls, "estimated_cost_usd": self.cost_usd(s)}


@dataclass
class ChatResult:
    message: Any
    finish_reason: str
    usage: Any
    latency_ms: float
    attempts: int
    raw: Any = field(repr=False, default=None)


def _is_content_filter(exc: openai.APIStatusError) -> bool:
    code = getattr(exc, "code", None)
    body = getattr(exc, "body", None)
    return code == "content_filter" or "content_filter" in str(body) or "content management policy" in str(exc).lower()


class LLMClient:
    def __init__(self, settings: Settings, client: Optional[Any] = None, sleep=time.sleep):
        self.s = settings
        self._sleep = sleep
        if client is not None:
            self.client = client
        elif settings.azure_configured:
            self.client = openai.AzureOpenAI(azure_endpoint=settings.azure_endpoint, api_key=settings.azure_api_key,
                                             api_version=settings.azure_api_version,
                                             timeout=settings.llm_timeout_seconds, max_retries=0)  # we retry ourselves
        else:
            self.client = None

    # ------------------------------------------------------------------ retry core
    def _with_retry(self, fn, purpose: str):
        if self.client is None:
            raise LLMError(503, "AI_NOT_CONFIGURED", "Azure OpenAI is not configured (see .env)")
        attempts = self.s.llm_max_retries + 1
        for attempt in range(1, attempts + 1):
            try:
                return fn(), attempt
            except openai.RateLimitError as exc:
                if attempt == attempts:
                    raise LLMError(429, "AI_RATE_LIMITED", "Azure OpenAI rate limit reached; please retry shortly")
                retry_after = None
                try:
                    retry_after = float(exc.response.headers.get("retry-after"))
                except (TypeError, ValueError, AttributeError):
                    pass
                self._backoff(attempt, purpose, "429_rate_limit", retry_after)
            except (openai.APITimeoutError, openai.APIConnectionError) as exc:
                if attempt == attempts:
                    raise LLMError(504, "AI_TIMEOUT", "Azure OpenAI did not respond in time")
                self._backoff(attempt, purpose, type(exc).__name__)
            except openai.BadRequestError as exc:
                if _is_content_filter(exc):
                    log_event("content_filter_triggered", logging.WARNING, purpose=purpose, where="prompt")
                    raise ContentFilteredError("prompt", str(exc)[:200])
                raise LLMError(502, "AI_BAD_REQUEST", f"Azure OpenAI rejected the request: {str(exc)[:200]}")
            except openai.AuthenticationError:
                raise LLMError(502, "AI_AUTH_FAILED", "Azure OpenAI authentication failed - check the API key")
            except openai.NotFoundError:
                raise LLMError(502, "AI_DEPLOYMENT_NOT_FOUND", "Azure OpenAI deployment not found - check deployment names / API version")
            except openai.InternalServerError:
                if attempt == attempts:
                    raise LLMError(502, "AI_UPSTREAM_ERROR", "Azure OpenAI returned a server error")
                self._backoff(attempt, purpose, "5xx")

    def _backoff(self, attempt: int, purpose: str, reason: str, retry_after: Optional[float] = None) -> None:
        delay = retry_after if retry_after is not None else self.s.llm_backoff_base_seconds * (2 ** (attempt - 1))
        delay = min(delay, 20.0) + random.uniform(0, self.s.llm_backoff_base_seconds * 0.25)
        log_event("llm_retry", logging.WARNING, purpose=purpose, attempt=attempt, reason=reason, sleep_s=round(delay, 2))
        self._sleep(delay)

    # ------------------------------------------------------------------ chat
    def chat(self, messages: list[dict], *, temperature: float, top_p: float, max_tokens: int, purpose: str,
             tools: Optional[list] = None, response_format: Optional[dict] = None, prompt_version: str = "",
             tool_choice: Optional[str] = None) -> ChatResult:
        est = count_message_tokens(messages)
        if est + max_tokens > self.s.model_context_window:
            raise LLMError(413, "CONTEXT_WINDOW_EXCEEDED",
                           f"Prompt (~{est} tokens) + max_tokens ({max_tokens}) exceeds the {self.s.model_context_window}-token context window")
        kwargs: dict = dict(model=self.s.chat_deployment, messages=messages, temperature=temperature,
                            top_p=top_p, max_tokens=max_tokens)
        if tools:
            kwargs.update(tools=tools, tool_choice=tool_choice or "auto")
        if response_format:
            kwargs["response_format"] = response_format
        start = time.perf_counter()
        resp, attempts = self._with_retry(lambda: self.client.chat.completions.create(**kwargs), purpose)
        latency = round((time.perf_counter() - start) * 1000, 1)
        choice = resp.choices[0]
        u = resp.usage
        log_event("llm_call", purpose=purpose, deployment=self.s.chat_deployment, prompt_version=prompt_version,
                  temperature=temperature, top_p=top_p, max_tokens=max_tokens, estimated_prompt_tokens=est,
                  prompt_tokens=getattr(u, "prompt_tokens", None), completion_tokens=getattr(u, "completion_tokens", None),
                  total_tokens=getattr(u, "total_tokens", None), finish_reason=choice.finish_reason,
                  latency_ms=latency, attempts=attempts)
        if choice.finish_reason == "content_filter":
            log_event("content_filter_triggered", logging.WARNING, purpose=purpose, where="completion")
            raise ContentFilteredError("completion")
        return ChatResult(message=choice.message, finish_reason=choice.finish_reason, usage=u,
                          latency_ms=latency, attempts=attempts, raw=resp)

    # ------------------------------------------------------------------ embeddings
    def embed(self, texts: list[str], purpose: str = "embedding") -> tuple[list[list[float]], int]:
        vectors: list[list[float]] = []
        tokens = 0
        for i in range(0, len(texts), 16):
            batch = texts[i:i + 16]
            start = time.perf_counter()
            resp, attempts = self._with_retry(
                lambda: self.client.embeddings.create(model=self.s.embedding_deployment, input=batch), purpose)
            used = getattr(resp.usage, "total_tokens", 0) or getattr(resp.usage, "prompt_tokens", 0) or 0
            tokens += used
            vectors.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
            log_event("embedding_call", purpose=purpose, deployment=self.s.embedding_deployment, inputs=len(batch),
                      tokens=used, latency_ms=round((time.perf_counter() - start) * 1000, 1), attempts=attempts)
        return vectors, tokens
