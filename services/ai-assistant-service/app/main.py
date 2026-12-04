"""ai-assistant-service: chat endpoint, RAG pipeline, prompt management, guardrails, audit log.
Owns the vector database (Qdrant collection) and the audit store (SQLite + JSONL in the ai-data volume)."""
from typing import Optional

from fastapi import Depends, Query

from app.audit import AuditLog
from app.chat import Assistant, Overrides
from app.common import ApiError, CurrentUser, create_app, get_current_user, health_response, log_event, require_admin
from app.config import settings
from app.llm import LLMClient, LLMError
from app.prompts import PromptRegistry
from app.rag import RagService
from app.schemas import ChatRequest, ExperimentRequest, ExplainRequest, IngestRequest, JudgeRequest, RetrieveRequest

app = create_app("ai-assistant-service", "Bank AI Assistant: RAG over Azure Blob documents, tool calling, guardrails, audit")

llm = LLMClient(settings)
rag = RagService(settings, llm)
prompts = PromptRegistry(settings.prompts_dir)
audit = AuditLog(settings.audit_db_path, settings.audit_jsonl_path)
assistant = Assistant(settings, llm, rag, prompts, audit)


def _strip_debug(resp: dict) -> dict:
    resp.pop("debug", None)
    return resp


@app.on_event("startup")
def startup() -> None:
    log_event("ai_service_config", azure_configured=settings.azure_configured, prompts=len(prompts.templates),
              **settings.public_view())
    for tid, ver in (("rag_answer", settings.prompt_version_rag), ("transaction_explain", settings.prompt_version_tx)):
        prompts.get(tid, ver)  # fail fast if the configured prompt version is missing


@app.get("/health")
def health():
    try:
        rag.qdrant.get_collections()
        qdrant = "ok"
    except Exception as exc:
        qdrant = f"error: {str(exc)[:60]}"
    return health_response({
        "vector_db": qdrant,
        # provider/model names are shown by GET /ai/config; health values must be exactly "ok"
        "llm_config": "ok" if settings.chat_configured else "not_configured",
        "embedding_config": "ok" if settings.embedding_configured else "not_configured",
        "blob_storage_config": "ok" if settings.storage_connection_string else "not_configured",
        "prompts_loaded": "ok" if prompts.templates else "missing",
        "audit_store": "ok",
    }, critical=("vector_db", "prompts_loaded"))


# ------------------------------------------------------------------ customer endpoints
@app.post("/ai/chat")
def chat(body: ChatRequest, user: CurrentUser = Depends(get_current_user)):
    """Policy/product Q&A via RAG. Transaction questions ("explain my last transactions") are routed to tool calling."""
    return _strip_debug(assistant.handle(user, body.message, "/ai/chat", account_id=body.account_id))


@app.post("/ai/explain-transactions")
def explain(body: ExplainRequest, user: CurrentUser = Depends(get_current_user)):
    return _strip_debug(assistant.handle(user, body.message, "/ai/explain-transactions", account_id=body.account_id,
                                         force_intent="transaction_explanation", limit=body.limit))


# ------------------------------------------------------------------ admin endpoints
@app.post("/ai/ingest")
def ingest(body: Optional[IngestRequest] = None, admin: CurrentUser = Depends(require_admin)):
    body = body or IngestRequest()
    try:
        return rag.ingest(collection=body.collection, chunk_size=body.chunk_size_tokens,
                          chunk_overlap=body.chunk_overlap_tokens, force=body.force)
    except LLMError as exc:
        raise ApiError(exc.status, exc.code, exc.message)
    except ValueError as exc:
        raise ApiError(400, "INVALID_INGEST_SETTINGS", str(exc))


@app.get("/ai/vector-stats")
def vector_stats(collection: Optional[str] = None, _: CurrentUser = Depends(require_admin)):
    return rag.collection_stats(collection)


@app.post("/ai/retrieve-debug")
def retrieve_debug(body: RetrieveRequest, _: CurrentUser = Depends(require_admin)):
    """Shows raw similarity scores - used to calibrate SIMILARITY_THRESHOLD."""
    try:
        hits, passing, tokens = rag.retrieve(body.question, body.top_k, 0.0, body.collection)
    except LLMError as exc:
        raise ApiError(exc.status, exc.code, exc.message)
    return {"question": body.question, "threshold_configured": settings.similarity_threshold, "embedding_tokens": tokens,
            "hits": [{**h.citation(), "would_pass": h.score >= settings.similarity_threshold, "preview": h.text[:160]} for h in hits]}


@app.get("/ai/audit")
def audit_log(_: CurrentUser = Depends(require_admin), limit: int = Query(default=20, ge=1, le=500),
              user_id: Optional[str] = None, outcome: Optional[str] = None):
    return {"items": audit.recent(limit, user_id, outcome)}


@app.get("/ai/usage/summary")
def usage_summary(_: CurrentUser = Depends(require_admin), include_experiments: bool = False):
    return {"pricing_usd_per_1m_tokens": {"input": settings.price_input_per_1m, "output": settings.price_output_per_1m,
                                          "embedding": settings.price_embedding_per_1m},
            **audit.usage_summary(include_experiments)}


@app.get("/ai/config")
def config(_: CurrentUser = Depends(require_admin)):
    return {"settings": settings.public_view(), "prompts": prompts.catalogue()}


@app.post("/ai/prompts/reload")
def reload_prompts(_: CurrentUser = Depends(require_admin)):
    prompts.reload()
    return {"reloaded": True, "prompts": prompts.catalogue()}


@app.post("/ai/experiment")
def experiment(body: ExperimentRequest, admin: CurrentUser = Depends(require_admin)):
    """Same pipeline as /ai/chat with one variable overridden (E1-E5). Returns debug info (retrieved chunks, raw output)."""
    ov = Overrides(prompt_version=body.prompt_version, temperature=body.temperature, top_p=body.top_p,
                   max_tokens=body.max_tokens, top_k=body.top_k, threshold=body.threshold, collection=body.collection,
                   use_rag=body.use_rag, experiment=True)
    try:
        return assistant.handle(admin, body.message, "/ai/experiment", overrides=ov)
    except KeyError as exc:
        raise ApiError(400, "UNKNOWN_PROMPT_VERSION", str(exc))


@app.post("/ai/experiment/judge")
def judge(body: JudgeRequest, _: CurrentUser = Depends(require_admin)):
    """LLM-as-judge used by experiment E5 to count unsupported statements."""
    try:
        return assistant.judge(body.question, body.answer, body.context)
    except LLMError as exc:
        raise ApiError(exc.status, exc.code, exc.message)
