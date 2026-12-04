"""Request models and the structured-output contract the model must follow."""
from __future__ import annotations

import json
import re
from typing import Optional

from pydantic import BaseModel, Field, ValidationError, field_validator


class ChatRequest(BaseModel):
    # hard cap protects the service; the configurable MAX_INPUT_CHARS limit is enforced in chat.py
    message: str = Field(min_length=1, max_length=20000)
    account_id: Optional[str] = Field(default=None, max_length=40)


class ExplainRequest(BaseModel):
    message: str = Field(default="Explain my last three transactions in plain language.", min_length=1, max_length=20000)
    account_id: Optional[str] = Field(default=None, max_length=40)
    limit: int = Field(default=3, ge=1, le=20)


class IngestRequest(BaseModel):
    collection: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_\-]{1,60}$")
    chunk_size_tokens: Optional[int] = Field(default=None, ge=100, le=2000)
    chunk_overlap_tokens: Optional[int] = Field(default=None, ge=0, le=500)
    force: bool = False


class RetrieveRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=8, ge=1, le=20)
    collection: Optional[str] = None


class ExperimentRequest(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    prompt_version: Optional[str] = None
    temperature: Optional[float] = Field(default=None, ge=0, le=2)
    top_p: Optional[float] = Field(default=None, gt=0, le=1)
    max_tokens: Optional[int] = Field(default=None, ge=16, le=4000)
    top_k: Optional[int] = Field(default=None, ge=1, le=20)
    threshold: Optional[float] = Field(default=None, ge=0, le=1)
    collection: Optional[str] = None
    use_rag: bool = True


class JudgeRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=8000)
    context: str = Field(default="", max_length=30000)
    question: str = Field(default="", max_length=2000)


class RagModelAnswer(BaseModel):
    """JSON contract for prompts/rag_answer v1+ : validated BEFORE anything is returned to the client."""
    answer: str = Field(min_length=1, max_length=4000)
    sources: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    answer_found: bool

    @field_validator("sources", mode="before")
    @classmethod
    def _normalise_sources(cls, v):
        if v is None:
            return []
        out = []
        for item in v:
            if isinstance(item, dict):  # tolerate {"source_id": "S1"} / {"id": "S1"}
                item = item.get("source_id") or item.get("id") or ""
            m = re.search(r"S\d+", str(item).upper())
            if m:
                out.append(m.group())
        return list(dict.fromkeys(out))


def parse_rag_answer(raw: str) -> Optional[RagModelAnswer]:
    if not raw:
        return None
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(json)?|```$", "", text, flags=re.M).strip()
    try:
        return RagModelAnswer.model_validate(json.loads(text))
    except (ValueError, ValidationError):
        return None
