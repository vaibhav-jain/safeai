FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
COPY README.md .

RUN pip install --no-cache-dir -e ".[dev]"

ENV PATH="/root/.local/bin:$PATH"

COPY src/ ./src/
COPY tests/ ./tests/

# Create data directory for database
RUN mkdir -p /app/data

# Set default database path
ENV DATABASE_PATH=/app/data/data.db

EXPOSE 8000

CMD ["uvicorn", "src.api.main:app", "--host", "0.0.0.0", "--port", "8000"]