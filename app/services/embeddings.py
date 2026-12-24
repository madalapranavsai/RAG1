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


def generate_embeddings(texts: List[str]) -> List[List[float]]:
    """
    Generates dense vector embeddings for a list of strings.
    Supports local 384-dim FastEmbed models (zero cost, in-process ONNX)
    or Google Gemini text-embedding-004.
    """
    if not texts:
        return []

    cleaned_texts = [t.replace("\n", " ").strip() for t in texts]

    if settings.EMBEDDING_PROVIDER == "gemini":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings
        embeddings_model = GoogleGenerativeAIEmbeddings(
            model="models/text-embedding-004",
            google_api_key=settings.GOOGLE_API_KEY,
        )
        return embeddings_model.embed_documents(cleaned_texts)

    model = get_fastembed_model()
    embeddings_generator = model.embed(cleaned_texts)
    return [embedding.tolist() for embedding in embeddings_generator]


def generate_embedding(text: str) -> List[float]:
    """
    Generates a single dense vector embedding for a query string.
    """
    results = generate_embeddings([text])
    return results[0] if results else []
