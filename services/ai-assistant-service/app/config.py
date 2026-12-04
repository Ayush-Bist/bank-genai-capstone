"""All AI settings come from environment variables (see .env.example). Nothing secret is hard-coded."""
import os
from dataclasses import dataclass


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return "" if value.startswith("<") else value  # treat placeholder values as unset


@dataclass(frozen=True)
class Settings:
    # Provider selection: LLM_PROVIDER=azure|groq, EMBEDDING_PROVIDER=azure|local
    llm_provider: str
    embedding_provider: str
    groq_api_key: str
    groq_base_url: str
    reasoning_effort: str
    # Azure OpenAI
    azure_endpoint: str
    azure_api_key: str
    azure_api_version: str
    chat_deployment: str
    embedding_deployment: str
    # Azure Blob Storage
    storage_connection_string: str
    storage_container: str
    # Vector DB
    qdrant_url: str
    collection: str
    # RAG
    chunk_size_tokens: int
    chunk_overlap_tokens: int
    top_k: int
    similarity_threshold: float
    context_token_budget: int
    # Generation (policy Q&A)
    temperature: float
    top_p: float
    max_output_tokens: int
    # Generation (transaction explanation)
    tx_temperature: float
    tx_max_output_tokens: int
    # LLM limits / robustness
    max_input_chars: int
    model_context_window: int
    llm_timeout_seconds: float
    llm_max_retries: int
    llm_backoff_base_seconds: float
    # Prompts
    prompts_dir: str
    prompt_version_rag: str
    prompt_version_tx: str
    # Governance
    rate_limit_per_minute: int
    low_confidence_threshold: float
    audit_db_path: str
    audit_jsonl_path: str
    disclaimer: str
    # Pricing (USD per 1M tokens) for cost estimates
    price_input_per_1m: float
    price_output_per_1m: float
    price_embedding_per_1m: float
    # Other services
    account_service_url: str
    transaction_service_url: str

    @property
    def provider_label(self) -> str:
        return "Groq" if self.llm_provider == "groq" else "Azure OpenAI"

    @property
    def chat_configured(self) -> bool:
        if self.llm_provider == "groq":
            return bool(self.groq_api_key and self.chat_deployment)
        return bool(self.azure_endpoint and self.azure_api_key and self.chat_deployment)

    @property
    def embedding_configured(self) -> bool:
        if self.embedding_provider == "local":
            return bool(self.embedding_deployment)
        return bool(self.azure_endpoint and self.azure_api_key and self.embedding_deployment)

    @property
    def azure_configured(self) -> bool:
        """True when the AI pipeline (chat + embeddings) is fully configured, whichever provider is used."""
        return self.chat_configured and self.embedding_configured

    def public_view(self) -> dict:
        """Settings that are safe to show (no keys, no connection strings)."""
        return {
            "llm_provider": self.llm_provider, "embedding_provider": self.embedding_provider,
            "reasoning_effort": self.reasoning_effort or None,
            "chat_deployment": self.chat_deployment, "embedding_deployment": self.embedding_deployment,
            "api_version": self.azure_api_version, "collection": self.collection,
            "chunk_size_tokens": self.chunk_size_tokens, "chunk_overlap_tokens": self.chunk_overlap_tokens,
            "top_k": self.top_k, "similarity_threshold": self.similarity_threshold,
            "context_token_budget": self.context_token_budget, "temperature": self.temperature, "top_p": self.top_p,
            "max_output_tokens": self.max_output_tokens, "tx_temperature": self.tx_temperature,
            "max_input_chars": self.max_input_chars, "prompt_version_rag": self.prompt_version_rag,
            "prompt_version_tx": self.prompt_version_tx, "rate_limit_per_minute": self.rate_limit_per_minute,
            "low_confidence_threshold": self.low_confidence_threshold,
        }


def load_settings() -> Settings:
    provider = _env("LLM_PROVIDER", "azure").lower()
    emb_provider = _env("EMBEDDING_PROVIDER", "azure").lower()
    return Settings(
        llm_provider=provider,
        embedding_provider=emb_provider,
        groq_api_key=_env("GROQ_API_KEY"),
        groq_base_url=_env("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
        reasoning_effort=_env("REASONING_EFFORT", "low" if provider == "groq" else ""),
        azure_endpoint=_env("AZURE_OPENAI_ENDPOINT"),
        azure_api_key=_env("AZURE_OPENAI_API_KEY"),
        azure_api_version=_env("AZURE_OPENAI_API_VERSION", "2024-10-21"),
        chat_deployment=_env("GROQ_CHAT_MODEL", "openai/gpt-oss-120b") if provider == "groq"
        else _env("AZURE_OPENAI_CHAT_DEPLOYMENT"),
        embedding_deployment=_env("LOCAL_EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5") if emb_provider == "local"
        else _env("AZURE_OPENAI_EMBEDDING_DEPLOYMENT"),
        storage_connection_string=_env("AZURE_STORAGE_CONNECTION_STRING"),
        storage_container=_env("AZURE_STORAGE_CONTAINER", "bank-policies"),
        qdrant_url=_env("QDRANT_URL", "http://qdrant:6333"),
        collection=_env("QDRANT_COLLECTION", "bank_policies"),
        chunk_size_tokens=int(_env("CHUNK_SIZE_TOKENS", "600")),
        chunk_overlap_tokens=int(_env("CHUNK_OVERLAP_TOKENS", "80")),
        top_k=int(_env("TOP_K", "4")),
        similarity_threshold=float(_env("SIMILARITY_THRESHOLD", "0.40")),
        context_token_budget=int(_env("CONTEXT_TOKEN_BUDGET", "3000")),
        temperature=float(_env("TEMPERATURE", "0.2")),
        top_p=float(_env("TOP_P", "1.0")),
        max_output_tokens=int(_env("MAX_OUTPUT_TOKENS", "500")),
        tx_temperature=float(_env("TX_TEMPERATURE", "0.3")),
        tx_max_output_tokens=int(_env("TX_MAX_OUTPUT_TOKENS", "600")),
        max_input_chars=int(_env("MAX_INPUT_CHARS", "2000")),
        model_context_window=int(_env("MODEL_CONTEXT_WINDOW", "128000")),
        llm_timeout_seconds=float(_env("LLM_TIMEOUT_SECONDS", "30")),
        llm_max_retries=int(_env("LLM_MAX_RETRIES", "3")),
        llm_backoff_base_seconds=float(_env("LLM_BACKOFF_BASE_SECONDS", "1.0")),
        prompts_dir=_env("PROMPTS_DIR", "/app/prompts"),
        prompt_version_rag=_env("PROMPT_VERSION_RAG", "v2"),
        prompt_version_tx=_env("PROMPT_VERSION_TX", "v1"),
        rate_limit_per_minute=int(_env("AI_RATE_LIMIT_PER_MINUTE", "10")),
        low_confidence_threshold=float(_env("LOW_CONFIDENCE_THRESHOLD", "0.5")),
        audit_db_path=_env("AUDIT_DB_PATH", "/data/audit.db"),
        audit_jsonl_path=_env("AUDIT_JSONL_PATH", "/data/audit.jsonl"),
        disclaimer=_env("AI_DISCLAIMER", "This answer was generated by an AI assistant for information only. "
                                         "It is not financial advice. Please confirm important details with the bank."),
        price_input_per_1m=float(_env("PRICE_INPUT_PER_1M", "0.15")),
        price_output_per_1m=float(_env("PRICE_OUTPUT_PER_1M", "0.60")),
        price_embedding_per_1m=float(_env("PRICE_EMBEDDING_PER_1M", "0.02")),
        account_service_url=_env("ACCOUNT_SERVICE_URL", "http://account-service:8000"),
        transaction_service_url=_env("TRANSACTION_SERVICE_URL", "http://transaction-service:8000"),
    )


settings = load_settings()
