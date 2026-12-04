"""Error-handling tests for the Azure OpenAI wrapper: 429 retry/back-off, timeout, content filter, JSON validation."""
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import openai
import pytest

from app.config import load_settings
from app.llm import ContentFilteredError, LLMClient, LLMError
from app.schemas import parse_rag_answer

REQ = httpx.Request("POST", "https://example.openai.azure.com/openai/deployments/x/chat/completions")


def _settings(monkeypatch, retries="3"):
    for k, v in {"AZURE_OPENAI_ENDPOINT": "https://example.openai.azure.com/", "AZURE_OPENAI_API_KEY": "test",
                 "AZURE_OPENAI_CHAT_DEPLOYMENT": "chat", "AZURE_OPENAI_EMBEDDING_DEPLOYMENT": "emb",
                 "LLM_MAX_RETRIES": retries, "LLM_BACKOFF_BASE_SECONDS": "0.01"}.items():
        monkeypatch.setenv(k, v)
    return load_settings()


def _ok_response(content='{"answer": "x", "sources": ["S1"], "confidence": 0.9, "answer_found": true}', finish="stop"):
    return SimpleNamespace(
        choices=[SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=content, tool_calls=None))],
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30, total_tokens=150))


def _rate_limit():
    return openai.RateLimitError("Too many requests", response=httpx.Response(429, request=REQ, headers={"retry-after": "0"}), body=None)


def _client(side_effect):
    fake = MagicMock()
    fake.chat.completions.create.side_effect = side_effect
    return fake


def _call(llm):
    return llm.chat([{"role": "user", "content": "hi"}], temperature=0.2, top_p=1.0, max_tokens=100, purpose="test")


def test_429_is_retried_then_succeeds(monkeypatch):
    sleeps = []
    fake = _client([_rate_limit(), _rate_limit(), _ok_response()])
    llm = LLMClient(_settings(monkeypatch), client=fake, sleep=sleeps.append)
    res = _call(llm)
    assert res.attempts == 3
    assert len(sleeps) == 2
    assert res.usage.total_tokens == 150


def test_429_gives_up_after_max_retries(monkeypatch):
    fake = _client([_rate_limit()] * 10)
    llm = LLMClient(_settings(monkeypatch, retries="2"), client=fake, sleep=lambda s: None)
    with pytest.raises(LLMError) as err:
        _call(llm)
    assert err.value.status == 429 and err.value.code == "AI_RATE_LIMITED"
    assert fake.chat.completions.create.call_count == 3


def test_backoff_is_exponential(monkeypatch):
    sleeps = []
    s = _settings(monkeypatch, retries="3")
    fake = _client([openai.APITimeoutError(request=REQ)] * 3 + [_ok_response()])
    LLMClient(s, client=fake, sleep=sleeps.append).chat([{"role": "user", "content": "hi"}], temperature=0, top_p=1,
                                                         max_tokens=10, purpose="t")
    assert sleeps[0] < sleeps[1] < sleeps[2]


def test_timeout_maps_to_504(monkeypatch):
    fake = _client([openai.APITimeoutError(request=REQ)] * 10)
    llm = LLMClient(_settings(monkeypatch, retries="1"), client=fake, sleep=lambda s: None)
    with pytest.raises(LLMError) as err:
        _call(llm)
    assert err.value.status == 504 and err.value.code == "AI_TIMEOUT"


def test_prompt_content_filter_is_not_retried(monkeypatch):
    body = {"code": "content_filter", "message": "The response was filtered due to the prompt triggering Azure OpenAI's content management policy."}
    exc = openai.BadRequestError("filtered", response=httpx.Response(400, request=REQ), body=body)
    fake = _client([exc])
    llm = LLMClient(_settings(monkeypatch), client=fake, sleep=lambda s: None)
    with pytest.raises(ContentFilteredError) as err:
        _call(llm)
    assert err.value.where == "prompt"
    assert fake.chat.completions.create.call_count == 1


def test_completion_content_filter_detected(monkeypatch):
    fake = _client([_ok_response(content=None, finish="content_filter")])
    llm = LLMClient(_settings(monkeypatch), client=fake, sleep=lambda s: None)
    with pytest.raises(ContentFilteredError) as err:
        _call(llm)
    assert err.value.where == "completion"


def test_context_window_guard(monkeypatch):
    monkeypatch.setenv("MODEL_CONTEXT_WINDOW", "50")
    llm = LLMClient(_settings(monkeypatch), client=_client([_ok_response()]), sleep=lambda s: None)
    with pytest.raises(LLMError) as err:
        llm.chat([{"role": "user", "content": "word " * 100}], temperature=0, top_p=1, max_tokens=10, purpose="t")
    assert err.value.code == "CONTEXT_WINDOW_EXCEEDED"


def test_not_configured(monkeypatch):
    for k in ("AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_API_KEY", "GROQ_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    llm = LLMClient(load_settings())
    with pytest.raises(LLMError) as err:
        _call(llm)
    assert err.value.code == "AI_NOT_CONFIGURED"


def test_groq_provider_settings(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "local")
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    monkeypatch.delenv("GROQ_CHAT_MODEL", raising=False)
    monkeypatch.delenv("LOCAL_EMBEDDING_MODEL", raising=False)
    monkeypatch.delenv("REASONING_EFFORT", raising=False)
    s = load_settings()
    assert s.provider_label == "Groq" and s.chat_deployment == "openai/gpt-oss-120b"
    assert s.embedding_deployment == "BAAI/bge-small-en-v1.5" and s.reasoning_effort == "low"
    assert s.chat_configured and s.embedding_configured and s.azure_configured
    assert "test-key" not in str(s.public_view())  # keys never exposed by /ai/config


def test_structured_output_validation():
    good = parse_rag_answer('{"answer": "INR 5,000", "sources": ["S1", {"source_id": "s2"}], "confidence": 0.8, "answer_found": true}')
    assert good and good.sources == ["S1", "S2"]
    assert parse_rag_answer("not json") is None
    assert parse_rag_answer('{"answer": "x", "sources": [], "confidence": 7, "answer_found": true}') is None  # confidence > 1
    assert parse_rag_answer('{"sources": [], "confidence": 0.5, "answer_found": true}') is None             # missing answer
    assert parse_rag_answer('```json\n{"answer": "a", "sources": ["S1"], "confidence": 0.5, "answer_found": true}\n```')
