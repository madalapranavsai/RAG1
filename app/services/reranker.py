import logging
import math
import threading
from typing import Any, Dict, List, Optional

from app.core.config import settings

logger = logging.getLogger(__name__)

_reranker_model: Optional[Any] = None
_reranker_model_name: Optional[str] = None
_reranker_lock = threading.Lock()


def get_reranker_model() -> Optional[Any]:
    """Thread-safe lazy loader for FastEmbed's local ONNX cross-encoder reranker."""
    global _reranker_model, _reranker_model_name
    if not settings.ENABLE_RERANKER:
        return None

    target_model = settings.RERANKER_MODEL or "Xenova/ms-marco-MiniLM-L-6-v2"
    if _reranker_model is None or _reranker_model_name != target_model:
        with _reranker_lock:
            if _reranker_model is None or _reranker_model_name != target_model:
                try:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder
                    _reranker_model = TextCrossEncoder(model_name=target_model)
                    _reranker_model_name = target_model
                except Exception as e:
                    logger.warning(f"Failed to initialize cross-encoder reranker ({target_model}): {e}")
                    return None

    return _reranker_model


def _sigmoid(logit: float) -> float:
    """Converts an unbounded cross-encoder logit into a 0..1 confidence score."""
    if logit >= 0:
        z = math.exp(-logit)
        return 1.0 / (1.0 + z)
    z = math.exp(logit)
    return z / (1.0 + z)


def rerank_chunks(
    query: str,
    chunks: List[Dict[str, Any]],
    top_k: int = 5,
    enabled: Optional[bool] = None,
) -> List[Dict[str, Any]]:
    """
    Reranks retrieved candidate chunks against the query using a local cross-encoder.
    Gracefully falls back to the input ordering if disabled or unavailable.
    """
    if not chunks:
        return []

    use_reranker = settings.ENABLE_RERANKER if enabled is None else enabled
    if not use_reranker or len(chunks) <= 1 or not query.strip():
        return chunks[:top_k]

    model = get_reranker_model()
    if model is None:
        return chunks[:top_k]

    try:
        documents = [str(c.get("content", "")) for c in chunks]
        scores = list(model.rerank(query.strip(), documents))

        scored_chunks: List[Dict[str, Any]] = []
        for chunk, raw_score in zip(chunks, scores):
            score_val = float(raw_score)
            enriched = dict(chunk)
            enriched["rerank_score"] = round(score_val, 4)
            enriched["rerank_confidence"] = round(_sigmoid(score_val), 4)
            scored_chunks.append(enriched)

        scored_chunks.sort(
            key=lambda c: (c.get("rerank_score", -999.0), c.get("similarity", 0.0)),
            reverse=True,
        )
        return scored_chunks[:top_k]
    except Exception as e:
        logger.warning(f"Cross-encoder reranking failed, falling back to retrieval order: {e}")
        return chunks[:top_k]
