import threading
from typing import Any, List, Optional
from app.core.config import settings

_fastembed_model: Optional[Any] = None
_fastembed_model_name: Optional[str] = None
_fastembed_lock = threading.Lock()


def get_fastembed_model():
    global _fastembed_model, _fastembed_model_name
    target_model = settings.EMBEDDING_MODEL or "sentence-transformers/all-MiniLM-L6-v2"

    if _fastembed_model is None or _fastembed_model_name != target_model:
        with _fastembed_lock:
            if _fastembed_model is None or _fastembed_model_name != target_model:
                from fastembed import TextEmbedding
                _fastembed_model = TextEmbedding(model_name=target_model)
                _fastembed_model_name = target_model

    return _fastembed_model


def _validate_embedding_dimensions(vectors: List[List[float]]) -> None:
    """Fails fast with an actionable message if provider dimensions disagree with pgvector schema."""
    expected_dim = settings.EMBEDDING_DIM
    if vectors and expected_dim and len(vectors[0]) != expected_dim:
        raise ValueError(
            f"Embedding dimension mismatch: provider '{settings.EMBEDDING_PROVIDER}' produced "
            f"{len(vectors[0])}-dim vectors, but EMBEDDING_DIM / pgvector schema expects {expected_dim}. "
            "Align EMBEDDING_PROVIDER, EMBEDDING_DIM, and the document_chunks vector column before indexing."
        )


def _get_gemini_embeddings_client():
    from langchain_google_genai import GoogleGenerativeAIEmbeddings
    return GoogleGenerativeAIEmbeddings(
        model="models/text-embedding-004",
        google_api_key=settings.GOOGLE_API_KEY,
    )


def generate_embeddings(texts: List[str], batch_size: Optional[int] = None) -> List[List[float]]:
    """
    Generates dense vector embeddings for document chunks in bounded batches
    to prevent CPU/memory spikes on large files.
    """
    if not texts:
        return []

    cleaned_texts = [t.replace("\n", " ").strip() for t in texts]
    step = max(1, batch_size if batch_size is not None else settings.EMBEDDING_BATCH_SIZE)

    if settings.EMBEDDING_PROVIDER == "gemini":
        client = _get_gemini_embeddings_client()
        all_vectors: List[List[float]] = []
        for i in range(0, len(cleaned_texts), step):
            batch_vecs = client.embed_documents(cleaned_texts[i : i + step])
            all_vectors.extend(batch_vecs)
        _validate_embedding_dimensions(all_vectors)
        return all_vectors

    model = get_fastembed_model()
    all_vectors = []
    for i in range(0, len(cleaned_texts), step):
        batch = cleaned_texts[i : i + step]
        embeddings_generator = model.embed(batch, batch_size=step)
        all_vectors.extend(embedding.tolist() for embedding in embeddings_generator)

    _validate_embedding_dimensions(all_vectors)
    return all_vectors


def generate_embedding(text: str) -> List[float]:
    """
    Generates a single dense vector embedding for a search query.
    Uses task-appropriate embed_query() when EMBEDDING_PROVIDER='gemini'.
    """
    cleaned = text.replace("\n", " ").strip()
    if not cleaned:
        return []

    if settings.EMBEDDING_PROVIDER == "gemini":
        client = _get_gemini_embeddings_client()
        vec = client.embed_query(cleaned)
        _validate_embedding_dimensions([vec])
        return vec

    results = generate_embeddings([cleaned], batch_size=1)
    return results[0] if results else []
