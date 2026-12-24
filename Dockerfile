# Stage 1: Build the React frontend with Vite
FROM node:22-alpine AS frontend-builder
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python Backend runtime (hardened non-root container)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    FASTEMBED_CACHE_PATH=/app/.cache/fastembed \
    PORT=8000

WORKDIR /app

# Create dedicated unprivileged user
RUN groupadd --system appuser && useradd --system --gid appuser --create-home appuser

# Install minimal runtime tools
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Pre-download FastEmbed embedding + cross-encoder reranker models into shared cache
RUN mkdir -p /app/.cache/fastembed && \
    python3 -c "from fastembed import TextEmbedding; from fastembed.rerank.cross_encoder import TextCrossEncoder; TextEmbedding('sentence-transformers/all-MiniLM-L6-v2'); TextCrossEncoder('Xenova/ms-marco-MiniLM-L-6-v2')"

# Copy application source code and evaluation benchmark
COPY app/ ./app/
COPY evals/ ./evals/
RUN mkdir -p static evals/reports

# Copy compiled React distribution from frontend-builder
COPY --from=frontend-builder /frontend/dist ./frontend/dist

# Ensure unprivileged runtime ownership
RUN chown -R appuser:appuser /app

USER appuser

EXPOSE 8000

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
