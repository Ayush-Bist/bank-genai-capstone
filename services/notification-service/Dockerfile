# notification-service - one image per service (Python 3.12 + FastAPI)
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1     PYTHONUNBUFFERED=1     PIP_DISABLE_PIP_VERSION_CHECK=1     SERVICE_NAME=notification-service
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# run as a non-root user; /data is the (optional) volume for file logs / audit store
RUN useradd --uid 10001 --create-home appuser && mkdir -p /data && chown -R appuser /data /app
USER appuser
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
