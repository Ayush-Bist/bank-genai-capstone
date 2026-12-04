# ai-assistant-service - one image per service (Python 3.12 + FastAPI)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1     PYTHONUNBUFFERED=1     PIP_DISABLE_PIP_VERSION_CHECK=1     SERVICE_NAME=ai-assistant-service
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
ENV TIKTOKEN_CACHE_DIR=/app/.tiktoken
# Pre-download tokenizer files at build time so token counting works without extra downloads at runtime
RUN python -c "import tiktoken; tiktoken.get_encoding('o200k_base'); tiktoken.get_encoding('cl100k_base')"
# Local embedding model (used when EMBEDDING_PROVIDER=local) is baked into the image: no download at runtime
ENV FASTEMBED_CACHE_PATH=/app/.fastembed
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
COPY tests ./tests
COPY app ./app
# run as a non-root user; /data is the (optional) volume for file logs / audit store
RUN useradd --uid 10001 --create-home appuser && mkdir -p /data && chown -R appuser /data /app
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
