"""RAG pipeline. Azure Blob Storage is the ONLY document source; Qdrant is the local vector DB.

Ingestion: list blobs -> download -> extract text per page (PDF/DOCX/TXT) -> token chunks with overlap
           -> Azure OpenAI embeddings -> upsert vectors + metadata (document name, blob path, page,
           chunk id, upload date, etag).
Re-ingestion: deterministic point IDs + etag comparison. Unchanged blobs are skipped, changed blobs
           have their old chunks deleted before the new ones are written, deleted blobs are purged.
           Running ingestion twice never duplicates chunks.
Query:     embed question -> top-k cosine search -> similarity threshold -> context token budget."""
from __future__ import annotations

import io
import os
import re
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional

import tiktoken
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance, FieldCondition, Filter, FilterSelector, MatchValue, PayloadSchemaType, PointStruct, VectorParams,
)

from app.common import log_event
from app.config import Settings
from app.llm import LLMClient, LLMError

try:
    _EMB_ENC = tiktoken.get_encoding("cl100k_base")  # tokenizer used by text-embedding-3-* / ada-002
except Exception:  # pragma: no cover
    _EMB_ENC = None

SUPPORTED = (".pdf", ".docx", ".txt")


def _tok(text: str) -> list[int]:
    return _EMB_ENC.encode(text) if _EMB_ENC else list(range(max(1, len(text) // 4)))


def _detok(tokens: list[int]) -> str:
    return _EMB_ENC.decode(tokens)


def clean(text: str) -> str:
    text = text.replace("\r", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# ----------------------------------------------------------------------------- extraction
def extract_pages(name: str, data: bytes) -> list[tuple[int, str]]:
    ext = os.path.splitext(name)[1].lower()
    if ext == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        return [(i + 1, clean(p.extract_text() or "")) for i, p in enumerate(reader.pages)]
    if ext == ".docx":
        import docx
        from docx.oxml.ns import qn

        doc = docx.Document(io.BytesIO(data))
        pages: dict[int, list[str]] = {1: []}
        page = 1
        for el in doc.element.body.iterchildren():
            if el.tag == qn("w:p"):
                text = "".join(t.text or "" for t in el.iter(qn("w:t")))
                if text.strip():
                    pages.setdefault(page, []).append(text)
                if any(br.get(qn("w:type")) == "page" for br in el.iter(qn("w:br"))):
                    page += 1
            elif el.tag == qn("w:tbl"):
                for row in el.iter(qn("w:tr")):
                    cells = ["".join(t.text or "" for t in tc.iter(qn("w:t"))) for tc in row.iter(qn("w:tc"))]
                    pages.setdefault(page, []).append(" | ".join(cells))
        return [(p, clean("\n".join(lines))) for p, lines in sorted(pages.items())]
    if ext == ".txt":
        text = data.decode("utf-8", errors="replace")
        return [(i + 1, clean(part)) for i, part in enumerate(text.split("\f"))]  # form-feed = page break
    raise ValueError(f"Unsupported file type: {name}")


def chunk_pages(pages: list[tuple[int, str]], size: int, overlap: int) -> list[dict]:
    """Token-based sliding window per page (keeps page numbers exact for citations)."""
    if overlap >= size:
        raise ValueError("chunk overlap must be smaller than chunk size")
    chunks, idx = [], 0
    step = size - overlap
    for page, text in pages:
        if not text.strip():
            continue
        tokens = _tok(text)
        start = 0
        while start < len(tokens):
            window = tokens[start:start + size]
            chunks.append({"page": page, "chunk_index": idx, "text": _detok(window) if _EMB_ENC else text,
                           "token_count": len(window)})
            idx += 1
            if start + size >= len(tokens):
                break
            start += step
    return chunks


def doc_title(name: str) -> str:
    return re.sub(r"[-_]+", " ", os.path.splitext(name)[0]).strip().title()


@dataclass
class RetrievedChunk:
    sid: str
    document: str
    page: int
    chunk_id: str
    score: float
    text: str
    blob_path: str

    def citation(self) -> dict:
        return {"source_id": self.sid, "document": self.document, "page": self.page,
                "chunk_id": self.chunk_id, "score": round(self.score, 4), "blob_path": self.blob_path}


class RagService:
    def __init__(self, settings: Settings, llm: LLMClient, qdrant: Optional[QdrantClient] = None):
        self.s = settings
        self.llm = llm
        self.qdrant = qdrant or QdrantClient(url=settings.qdrant_url, timeout=15)

    # ------------------------------------------------------------------ blob
    def _container(self):
        if not self.s.storage_connection_string:
            raise LLMError(503, "BLOB_NOT_CONFIGURED", "AZURE_STORAGE_CONNECTION_STRING is not set")
        from azure.storage.blob import BlobServiceClient

        return BlobServiceClient.from_connection_string(self.s.storage_connection_string).get_container_client(self.s.storage_container)

    # ------------------------------------------------------------------ vector db helpers
    def _ensure_collection(self, name: str, dim: int) -> None:
        if not self.qdrant.collection_exists(name):
            self.qdrant.create_collection(name, vectors_config=VectorParams(size=dim, distance=Distance.COSINE))
            self.qdrant.create_payload_index(name, field_name="document_name", field_schema=PayloadSchemaType.KEYWORD)
            log_event("vector_collection_created", collection=name, dim=dim)

    @staticmethod
    def _doc_filter(document_name: str) -> Filter:
        return Filter(must=[FieldCondition(key="document_name", match=MatchValue(value=document_name))])

    def _indexed_documents(self, collection: str) -> dict[str, dict]:
        """document_name -> {etag, chunks}"""
        docs: dict[str, dict] = {}
        if not self.qdrant.collection_exists(collection):
            return docs
        offset = None
        while True:
            points, offset = self.qdrant.scroll(collection, limit=256, offset=offset, with_vectors=False,
                                                with_payload=["document_name", "etag", "upload_date", "page"])
            for p in points:
                d = docs.setdefault(p.payload["document_name"], {"etag": p.payload.get("etag"), "chunks": 0,
                                                                 "upload_date": p.payload.get("upload_date"), "pages": set()})
                d["chunks"] += 1
                d["pages"].add(p.payload.get("page"))
            if offset is None:
                break
        for d in docs.values():
            d["pages"] = len(d["pages"])
        return docs

    # ------------------------------------------------------------------ ingestion
    def ingest(self, collection: Optional[str] = None, chunk_size: Optional[int] = None,
               chunk_overlap: Optional[int] = None, force: bool = False) -> dict:
        collection = collection or self.s.collection
        size = chunk_size or self.s.chunk_size_tokens
        overlap = self.s.chunk_overlap_tokens if chunk_overlap is None else chunk_overlap
        started = time.perf_counter()
        stats = {"collection": collection, "container": self.s.storage_container, "chunk_size_tokens": size,
                 "chunk_overlap_tokens": overlap, "blobs_seen": 0, "ingested": 0, "skipped_unchanged": 0,
                 "removed": 0, "chunks_upserted": 0, "chunks_deleted": 0, "embedding_tokens": 0, "documents": [], "errors": []}
        container = self._container()
        indexed = self._indexed_documents(collection)
        seen: set[str] = set()
        log_event("ingestion_started", collection=collection, chunk_size=size, overlap=overlap, force=force)

        for blob in container.list_blobs():
            if not blob.name.lower().endswith(SUPPORTED):
                continue
            stats["blobs_seen"] += 1
            seen.add(blob.name)
            etag = (blob.etag or "").strip('"')
            prev = indexed.get(blob.name)
            if prev and prev["etag"] == etag and not force:
                stats["skipped_unchanged"] += 1
                stats["documents"].append({"document": blob.name, "status": "unchanged", "chunks": prev["chunks"]})
                log_event("ingest_document_skipped", document=blob.name, reason="etag unchanged")
                continue
            try:
                data = container.download_blob(blob.name).readall()
                pages = extract_pages(blob.name, data)
                chunks = chunk_pages(pages, size, overlap)
                if not chunks:
                    raise ValueError("no extractable text")
                title = doc_title(blob.name)
                vectors, tokens = self.llm.embed([f"{title}\n{c['text']}" for c in chunks], purpose="ingestion")
                stats["embedding_tokens"] += tokens
                self._ensure_collection(collection, len(vectors[0]))
                if prev:  # changed blob: remove its old chunks first (no duplicates, no stale text)
                    self.qdrant.delete(collection, points_selector=FilterSelector(filter=self._doc_filter(blob.name)))
                    stats["chunks_deleted"] += prev["chunks"]
                upload_date = blob.last_modified.isoformat() if blob.last_modified else None
                points = []
                for c, v in zip(chunks, vectors):
                    chunk_id = f"{blob.name}::p{c['page']}::c{c['chunk_index']}"
                    points.append(PointStruct(
                        id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{collection}|{chunk_id}")), vector=v,
                        payload={"document_name": blob.name, "title": title,
                                 "blob_path": f"{self.s.storage_container}/{blob.name}", "page": c["page"],
                                 "chunk_id": chunk_id, "chunk_index": c["chunk_index"], "upload_date": upload_date,
                                 "etag": etag, "token_count": c["token_count"], "chunk_size_tokens": size,
                                 "chunk_overlap_tokens": overlap, "ingested_at": datetime.now(timezone.utc).isoformat(),
                                 "text": c["text"]}))
                for i in range(0, len(points), 64):
                    self.qdrant.upsert(collection, points=points[i:i + 64], wait=True)
                stats["ingested"] += 1
                stats["chunks_upserted"] += len(points)
                stats["documents"].append({"document": blob.name, "status": "updated" if prev else "new",
                                           "pages": len(pages), "chunks": len(points), "embedding_tokens": tokens})
                log_event("ingest_document", document=blob.name, blob_path=f"{self.s.storage_container}/{blob.name}",
                          pages=len(pages), chunks=len(points), embedding_tokens=tokens, status="updated" if prev else "new")
            except Exception as exc:
                stats["errors"].append({"document": blob.name, "error": str(exc)[:200]})
                log_event("ingest_document_failed", document=blob.name, error=str(exc)[:200])

        for name, info in indexed.items():  # blobs deleted from storage -> purge their chunks
            if name not in seen:
                self.qdrant.delete(collection, points_selector=FilterSelector(filter=self._doc_filter(name)))
                stats["removed"] += 1
                stats["chunks_deleted"] += info["chunks"]
                stats["documents"].append({"document": name, "status": "removed", "chunks": 0})
                log_event("ingest_document_removed", document=name, chunks_deleted=info["chunks"])

        stats["collection_points_total"] = self.qdrant.count(collection, exact=True).count if self.qdrant.collection_exists(collection) else 0
        stats["duration_ms"] = round((time.perf_counter() - started) * 1000, 1)
        log_event("ingestion_finished", **{k: v for k, v in stats.items() if k not in ("documents",)})
        return stats

    def collection_stats(self, collection: Optional[str] = None) -> dict:
        collection = collection or self.s.collection
        if not self.qdrant.collection_exists(collection):
            return {"collection": collection, "exists": False, "points": 0, "documents": []}
        docs = self._indexed_documents(collection)
        return {"collection": collection, "exists": True, "points": self.qdrant.count(collection, exact=True).count,
                "documents": [{"document": n, **d} for n, d in sorted(docs.items())],
                "collections_available": [c.name for c in self.qdrant.get_collections().collections]}

    # ------------------------------------------------------------------ retrieval
    def retrieve(self, question: str, top_k: Optional[int] = None, threshold: Optional[float] = None,
                 collection: Optional[str] = None) -> tuple[list[RetrievedChunk], list[RetrievedChunk], int]:
        """Returns (all_hits, hits_passing_threshold_within_budget, embedding_tokens)."""
        collection = collection or self.s.collection
        top_k = top_k or self.s.top_k
        threshold = self.s.similarity_threshold if threshold is None else threshold
        if not self.qdrant.collection_exists(collection):
            return [], [], 0
        vectors, tokens = self.llm.embed([question], purpose="query")
        res = self.qdrant.query_points(collection, query=vectors[0], limit=top_k, with_payload=True)
        hits = [RetrievedChunk(sid=f"S{i + 1}", document=p.payload["document_name"], page=p.payload.get("page"),
                               chunk_id=p.payload.get("chunk_id"), score=float(p.score), text=p.payload.get("text", ""),
                               blob_path=p.payload.get("blob_path", "")) for i, p in enumerate(res.points)]
        passing, used = [], 0
        for h in hits:
            if h.score < threshold:
                continue
            t = len(_tok(h.text))
            if used + t > self.s.context_token_budget and passing:
                break  # context-window budget: drop lower-ranked chunks
            passing.append(h)
            used += t
        log_event("retrieval", collection=collection, top_k=top_k, threshold=threshold,
                  scores=[round(h.score, 3) for h in hits], passing=len(passing), context_tokens=used)
        return hits, passing, tokens
