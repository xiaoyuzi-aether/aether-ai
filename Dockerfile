FROM python:3.11-slim

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY configs/ ./configs/

RUN pip install --no-cache-dir -e ".[retrieval]" \
    && mkdir -p /app/data

ENV POLICY_PATH=configs/policies.yaml \
    AUDIT_DB_PATH=/app/data/audit.db \
    SETTLEMENT_DB_PATH=/app/data/settlement.db

VOLUME ["/app/data"]

EXPOSE 8765

CMD ["uvicorn", "ether_ai.api:app", "--host", "0.0.0.0", "--port", "8765"]
