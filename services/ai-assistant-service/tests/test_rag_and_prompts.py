"""Chunking, extraction and prompt-template tests (no Azure calls)."""
import os
from pathlib import Path

import pytest

from app.prompts import PromptRegistry
from app.rag import chunk_pages, extract_pages

_HERE = Path(__file__).resolve()
# in the container PROMPTS_DIR=/app/prompts (mounted); locally fall back to <repo>/prompts
PROMPTS_DIR = os.getenv("PROMPTS_DIR") or str(_HERE.parents[min(3, len(_HERE.parents) - 1)] / "prompts")


def test_chunks_overlap_and_keep_page_numbers():
    text = " ".join(f"word{i}" for i in range(1500))
    chunks = chunk_pages([(1, text), (2, "short page two")], size=300, overlap=50)
    assert chunks[0]["page"] == 1 and chunks[-1]["page"] == 2
    assert all(c["token_count"] <= 300 for c in chunks)
    # consecutive chunks on the same page share overlapping text
    assert chunks[0]["text"].split()[-1] in chunks[1]["text"]
    assert [c["chunk_index"] for c in chunks] == list(range(len(chunks)))


def test_overlap_must_be_smaller_than_size():
    with pytest.raises(ValueError):
        chunk_pages([(1, "x")], size=100, overlap=100)


def test_txt_form_feed_pages():
    pages = extract_pages("doc.txt", "page one text\fpage two text".encode())
    assert pages == [(1, "page one text"), (2, "page two text")]


@pytest.mark.skipif(not Path(PROMPTS_DIR).exists(), reason="prompts folder not mounted")
def test_prompt_registry_versions_and_rendering():
    reg = PromptRegistry(PROMPTS_DIR)
    for tid, ver in [("rag_answer", "v0"), ("rag_answer", "v1"), ("rag_answer", "v2"), ("transaction_explain", "v1")]:
        assert reg.get(tid, ver).version == ver
    v2 = reg.get("rag_answer", "v2")
    assert len(v2.few_shot) >= 2 and v2.json_output
    assert "answer only from the provided context" in v2.system.lower()
    msgs = v2.render(context="[S1] (document: a.pdf, page 1)\nFee is INR 10", question="What is the fee?")
    assert msgs[0]["role"] == "system" and "What is the fee?" in msgs[-1]["content"]
    assert len(msgs) == 1 + 2 * len(v2.few_shot) + 1
