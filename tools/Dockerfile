# Helper image for smoke tests, document upload, guardrail tests and experiments.
# It only talks to the api-gateway over the compose network. Not started by `docker compose up`.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN pip install --no-cache-dir requests==2.32.3 PyYAML==6.0.2
WORKDIR /work
CMD ["python", "scripts/smoke_test.py"]
