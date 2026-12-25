import os
from typing import Optional
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict

# Ensure .env is loaded into os.environ
load_dotenv()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # App Settings
    APP_NAME: str = "DocuMind RAG"
    ENVIRONMENT: str = "development"
    PORT: int = 8000
    HOST: str = "0.0.0.0"

    # Supabase Settings
    SUPABASE_URL: str = os.getenv("SUPABASE_URL", os.getenv("NEXT_PUBLIC_SUPABASE_URL", "http://localhost:54321"))
    SUPABASE_ANON_KEY: str = os.getenv("SUPABASE_ANON_KEY", os.getenv("NEXT_PUBLIC_SUPABASE_ANON_KEY", ""))
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")

    # Google Gemini Settings
    GOOGLE_API_KEY: Optional[str] = os.getenv("GOOGLE_API_KEY", os.getenv("GEMINI_API_KEY", ""))
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
    EVAL_GEMINI_MODEL: Optional[str] = os.getenv("EVAL_GEMINI_MODEL") or None

    # Embeddings
    # 'local' uses FastEmbed (384-dim: sentence-transformers/all-MiniLM-L6-v2 or BAAI/bge-small-en-v1.5)
    # 'gemini' uses Google text-embedding-004 (768-dim)
    EMBEDDING_PROVIDER: str = os.getenv("EMBEDDING_PROVIDER", "local")
    EMBEDDING_MODEL: str = os.getenv("EMBEDDING_MODEL", "sentence-transformers/all-MiniLM-L6-v2")
    EMBEDDING_DIM: int = int(os.getenv("EMBEDDING_DIM", "384"))
    EMBEDDING_BATCH_SIZE: int = int(os.getenv("EMBEDDING_BATCH_SIZE", "32"))

    # Chunking & Retrieval Tuning
    # 900 chars (~180-225 tokens) fits safely inside all-MiniLM-L6-v2's 256-token window with zero truncation
    CHUNK_SIZE: int = int(os.getenv("CHUNK_SIZE", "900"))
    CHUNK_OVERLAP: int = int(os.getenv("CHUNK_OVERLAP", "180"))
    RETRIEVAL_CANDIDATE_K: int = int(os.getenv("RETRIEVAL_CANDIDATE_K", "15"))
    RETRIEVAL_FINAL_K: int = int(os.getenv("RETRIEVAL_FINAL_K", "5"))

    # Generation History Bounds
    MAX_GENERATION_HISTORY_TURNS: int = int(os.getenv("MAX_GENERATION_HISTORY_TURNS", "10"))
    MAX_GENERATION_HISTORY_CHARS: int = int(os.getenv("MAX_GENERATION_HISTORY_CHARS", "12000"))

    # Local Cross-Encoder Reranker (FastEmbed ONNX, ~80MB)
    ENABLE_RERANKER: bool = os.getenv("ENABLE_RERANKER", "true").lower() not in ("0", "false", "no")
    RERANKER_MODEL: str = os.getenv("RERANKER_MODEL", "Xenova/ms-marco-MiniLM-L-6-v2")
    # Skip redundant LLM document grading when cross-encoder confidence is high
    RERANK_FAST_PASS_THRESHOLD: float = float(os.getenv("RERANK_FAST_PASS_THRESHOLD", "0.80"))
    RERANK_FAST_PASS_KEEP_MIN: float = float(os.getenv("RERANK_FAST_PASS_KEEP_MIN", "0.35"))
    PREWARM_LOCAL_MODELS: bool = os.getenv("PREWARM_LOCAL_MODELS", "false").lower() in ("1", "true", "yes")

    # Workspace Free-Tier Quotas & Rate Limits
    MAX_DOCUMENTS: int = int(os.getenv("MAX_DOCUMENTS", "50"))
    MAX_CHUNKS: int = int(os.getenv("MAX_CHUNKS", "2500"))
    MAX_TOKENS: int = int(os.getenv("MAX_TOKENS", "500000"))
    ENFORCE_QUOTAS: bool = os.getenv("ENFORCE_QUOTAS", "true").lower() not in ("0", "false", "no")


settings = Settings()
